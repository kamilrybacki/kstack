"""The hub manifest walk rejects Windows junctions and other name-surrogate reparse points like symlinks.

Path.is_symlink() is False for a junction, so the walk uses kstack_apply.safefs.is_symlink. Fake lstat
results let this run on any OS; the helper itself is covered by test_kstack_apply_junctions.py."""
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_hub import HubError  # noqa: E402
from kstack_hub.manifest import collect, validate_manifest  # noqa: E402

JUNCTION_TAG = 0xA0000003
CLOUD_TAG = 0x9000001A


def fake_info(mode=stat.S_IFDIR | 0o777, tag=0):
    return SimpleNamespace(st_mode=mode, st_reparse_tag=tag, st_size=0)


def patch_lstat(monkeypatch, victim, info):
    real = os.lstat

    def fake(path, *args, **kwargs):
        if Path(path) == victim:
            return info
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, 'lstat', fake)


def manifest(root, recursive=True):
    return validate_manifest({'version': 1, 'symlinks': [], 'files': [
        {'root': root, 'pattern': '*.md', 'recursive': recursive, 'target': 'out'}]})


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    (root / 'skills' / 'alpha' / 'sub').mkdir(parents=True)
    (root / 'skills' / 'alpha' / 'SKILL.md').write_text('alpha\n')
    (root / 'skills' / 'alpha' / 'sub' / 'inner.md').write_text('inner\n')
    return root


def test_ordinary_tree_is_collected(repo):
    files, _ = collect(repo, manifest('skills/alpha'))
    assert [item.source for item in files] == ['skills/alpha/SKILL.md', 'skills/alpha/sub/inner.md']


def test_junction_directory_in_the_source_tree_is_rejected(repo, monkeypatch):
    patch_lstat(monkeypatch, repo / 'skills' / 'alpha' / 'sub', fake_info(tag=JUNCTION_TAG))
    with pytest.raises(HubError, match='symlink in source tree'):
        collect(repo, manifest('skills/alpha'))


def test_junction_in_the_manifest_root_path_is_rejected(repo, monkeypatch):
    patch_lstat(monkeypatch, repo / 'skills', fake_info(tag=JUNCTION_TAG))
    with pytest.raises(HubError, match='passes through a symlink'):
        collect(repo, manifest('skills/alpha'))


def test_junction_as_the_manifest_root_itself_is_rejected(repo, monkeypatch):
    patch_lstat(monkeypatch, repo / 'skills' / 'alpha', fake_info(tag=JUNCTION_TAG))
    with pytest.raises(HubError, match='passes through a symlink'):
        collect(repo, manifest('skills/alpha'))


def test_name_surrogate_reparse_file_is_rejected(repo, monkeypatch):
    patch_lstat(monkeypatch, repo / 'skills' / 'alpha' / 'SKILL.md', fake_info(stat.S_IFREG | 0o644, tag=JUNCTION_TAG))
    with pytest.raises(HubError, match='non-regular file'):
        collect(repo, manifest('skills/alpha'))


def test_cloud_placeholder_directory_and_file_stay_ordinary(repo, monkeypatch):
    real = os.lstat
    folder, leaf = repo / 'skills' / 'alpha' / 'sub', repo / 'skills' / 'alpha' / 'SKILL.md'

    def fake(path, *args, **kwargs):
        if Path(path) == folder:
            return fake_info(tag=CLOUD_TAG)
        if Path(path) == leaf:
            return fake_info(stat.S_IFREG | 0o644, tag=CLOUD_TAG)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, 'lstat', fake)
    files, _ = collect(repo, manifest('skills/alpha'))
    assert len(files) == 2
