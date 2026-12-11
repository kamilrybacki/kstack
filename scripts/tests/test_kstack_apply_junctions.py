"""Windows junctions (mount points) and other name-surrogate reparse points are links.

os.lstat reports a junction as a plain directory (S_ISLNK False) with st_reparse_tag 0xA0000003, and
Path.is_symlink() is False for it. The receiver must treat it as a link everywhere: never descend into it,
never rmtree it, never accept it as a managed ancestor. Fake stat objects let this run on Linux; the real
mklink /J test only runs on win32 (the Windows CI job)."""
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import core, fsretry, safefs  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

JUNCTION_TAG = 0xA0000003
SYMLINK_TAG = 0xA000000C
CLOUD_TAG = 0x9000001A
APPEXEC_TAG = 0x8000001B


def fake_info(mode=stat.S_IFDIR | 0o777, tag=0):
    return SimpleNamespace(st_mode=mode, st_reparse_tag=tag, st_size=0)


@pytest.mark.parametrize('info,expected', [
    (fake_info(stat.S_IFLNK | 0o777), True),
    (fake_info(tag=JUNCTION_TAG), True),
    (fake_info(stat.S_IFREG | 0o644, tag=SYMLINK_TAG), True),
    (fake_info(tag=CLOUD_TAG), False),
    (fake_info(tag=APPEXEC_TAG), False),
    (fake_info(), False),
    (SimpleNamespace(st_mode=stat.S_IFDIR | 0o755), False),
])
def test_is_link_info_truth_table(info, expected):
    assert safefs.is_link_info(info) is expected


def _patch_lstat(monkeypatch, victim: Path, info):
    real = os.lstat

    def fake(path, *args, **kwargs):
        if Path(path) == victim:
            return info
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, 'lstat', fake)


def test_is_symlink_helper_matches_pathlib_for_ordinary_paths(tmp_path):
    (tmp_path / 'f').write_text('x')
    (tmp_path / 'd').mkdir()
    assert not safefs.is_symlink(tmp_path / 'f')
    assert not safefs.is_symlink(tmp_path / 'd')
    assert not safefs.is_symlink(tmp_path / 'missing')
    assert not safefs.is_symlink(tmp_path / 'f' / 'below-a-file')
    if hasattr(os, 'symlink'):
        os.symlink(tmp_path / 'f', tmp_path / 'link')
        assert safefs.is_symlink(tmp_path / 'link')


def test_is_symlink_helper_sees_a_junction(tmp_path, monkeypatch):
    junction = tmp_path / 'junction'
    junction.mkdir()
    _patch_lstat(monkeypatch, junction, fake_info(tag=JUNCTION_TAG))
    assert safefs.is_symlink(junction)


def test_kind_reports_link_for_a_junction(tmp_path, monkeypatch):
    junction = tmp_path / 'junction'
    junction.mkdir()
    monkeypatch.setattr(safefs, 'NOFOLLOW', False)
    _patch_lstat(monkeypatch, junction, fake_info(tag=JUNCTION_TAG))
    assert safefs.kind(junction) == 'link'


def test_kind_keeps_reporting_dir_for_a_cloud_placeholder_directory(tmp_path, monkeypatch):
    folder = tmp_path / 'onedrive'
    folder.mkdir()
    monkeypatch.setattr(safefs, 'NOFOLLOW', False)
    _patch_lstat(monkeypatch, folder, fake_info(tag=CLOUD_TAG))
    assert safefs.kind(folder) == 'dir'


def _record_removals(monkeypatch):
    calls = []
    monkeypatch.setattr(fsretry, 'rmtree', lambda path, *a, **k: calls.append(('rmtree', Path(path))))
    monkeypatch.setattr(fsretry, 'unlink', lambda path, *a, **k: calls.append(('unlink', Path(path))))
    return calls


def test_remove_tree_unlinks_a_junction_instead_of_recursing(tmp_path, monkeypatch):
    junction = tmp_path / 'junction'
    junction.mkdir()
    monkeypatch.setattr(safefs, 'NOFOLLOW', False)
    _patch_lstat(monkeypatch, junction, fake_info(tag=JUNCTION_TAG))
    calls = _record_removals(monkeypatch)
    safefs.remove_tree(junction)
    assert calls == [('unlink', junction)]


def test_unlink_leaf_removes_a_junction_as_a_leaf(tmp_path, monkeypatch):
    junction = tmp_path / 'junction'
    junction.mkdir()
    monkeypatch.setattr(safefs, 'NOFOLLOW', False)
    _patch_lstat(monkeypatch, junction, fake_info(tag=JUNCTION_TAG))
    calls = _record_removals(monkeypatch)
    assert safefs.unlink_leaf(junction) is True
    assert calls == [('unlink', junction)]


def test_remove_tree_still_recurses_into_a_real_directory(tmp_path, monkeypatch):
    real = tmp_path / 'real'
    real.mkdir()
    monkeypatch.setattr(safefs, 'NOFOLLOW', False)
    calls = _record_removals(monkeypatch)
    safefs.remove_tree(real)
    assert calls == [('rmtree', real)]


class _FakeEntry:
    def __init__(self, real, info):
        self._real, self._info = real, info
        self.name = real.name

    def stat(self, follow_symlinks=True):
        return self._info if not follow_symlinks else self._real.stat(follow_symlinks=True)


class _FakeScan:
    def __init__(self, scan, fakes):
        self._scan, self._fakes = scan, fakes

    def __enter__(self):
        self._scan.__enter__()
        return self

    def __exit__(self, *exc):
        return self._scan.__exit__(*exc)

    def __iter__(self):
        for entry in self._scan:
            fake = self._fakes.get(entry.name)
            yield _FakeEntry(entry, fake) if fake else entry


def _junction_tree(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    (root / 'junction').mkdir(parents=True)
    (root / 'junction' / 'inside.txt').write_text('target contents')
    (root / 'plain').mkdir()
    (root / 'plain' / 'kept.txt').write_text('x')
    real_scandir = os.scandir
    monkeypatch.setattr(safefs, 'NOFOLLOW', False)
    monkeypatch.setattr(safefs.os, 'scandir',
                        lambda p: _FakeScan(real_scandir(p), {'junction': fake_info(tag=JUNCTION_TAG)}))
    return root


def test_walk_reports_a_junction_as_a_link_and_does_not_descend(tmp_path, monkeypatch):
    root = _junction_tree(tmp_path, monkeypatch)
    entries = {entry.relative: entry for entry in safefs.walk(root)}
    assert entries['junction'].is_link()
    assert not entries['junction'].is_dir()
    assert 'junction/inside.txt' not in entries
    assert entries['plain'].is_dir() and not entries['plain'].is_link()
    assert 'plain/kept.txt' in entries


def test_exclusive_extras_refuses_a_junction_inside_a_managed_directory(tmp_path, monkeypatch):
    root = _junction_tree(tmp_path, monkeypatch)
    with pytest.raises(ProtocolError):
        core.exclusive_extras(root, set())


def test_no_symlink_ancestors_rejects_a_junction_component(tmp_path, monkeypatch):
    junction = tmp_path / 'junction'
    (junction / 'child').mkdir(parents=True)
    _patch_lstat(monkeypatch, junction, fake_info(tag=JUNCTION_TAG))
    with pytest.raises(ProtocolError):
        core.no_symlink_ancestors(junction / 'child' / 'leaf')


def test_no_symlink_ancestors_accepts_plain_directories(tmp_path):
    (tmp_path / 'a' / 'b').mkdir(parents=True)
    core.no_symlink_ancestors(tmp_path / 'a' / 'b' / 'leaf')


def test_receiver_never_asks_pathlib_whether_something_is_a_symlink():
    """Path.is_symlink() is False for a junction. Only safefs.is_symlink may be used."""
    package = Path(__file__).resolve().parents[1] / 'kstack_apply'
    offenders = []
    for source in sorted(package.glob('*.py')):
        for number, line in enumerate(source.read_text(encoding='utf-8').splitlines(), 1):
            if re.search(r'\.is_symlink\(', line) and 'safefs.is_symlink' not in line:
                offenders.append(f'{source.name}:{number}: {line.strip()}')
    assert not offenders, offenders


def test_stat_islnk_is_confined_to_posix_only_descriptor_code():
    package = Path(__file__).resolve().parents[1] / 'kstack_apply'
    allowed = {'safefs.py'}
    offenders = [f'{source.name}:{number}'
                 for source in sorted(package.glob('*.py')) if source.name not in allowed
                 for number, line in enumerate(source.read_text(encoding='utf-8').splitlines(), 1)
                 if 'S_ISLNK' in line]
    assert not offenders, offenders


@pytest.mark.skipif(sys.platform != 'win32', reason='mklink /J exists only on Windows')
def test_real_junction_is_a_link_and_removal_spares_its_target(tmp_path):
    target = tmp_path / 'target'
    target.mkdir()
    (target / 'precious.txt').write_text('keep me')
    junction = tmp_path / 'junction'
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(target)], check=True,
                   stdout=subprocess.DEVNULL)
    assert not junction.is_symlink()  # the pathlib gap this module closes
    assert safefs.is_symlink(junction)
    assert safefs.kind(junction) == 'link'
    assert [entry.relative for entry in safefs.walk(tmp_path)
            if entry.relative.startswith('junction/')] == []
    with pytest.raises(ProtocolError):
        core.no_symlink_ancestors(junction / 'leaf')
    safefs.remove_tree(junction)
    assert not junction.exists()
    assert (target / 'precious.txt').read_text() == 'keep me'
