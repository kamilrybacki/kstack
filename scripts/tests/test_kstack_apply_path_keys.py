"""Windows paths compare case-insensitively. The injectable windows=True paths run on Linux, where the
filesystem is case-sensitive, so two spellings can coexist and expose key mismatches. Fixtures only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import core  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='needs a case-sensitive filesystem to hold both spellings')


def _home(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    return home


def _bundle(payload=b'hub bytes'):
    import io
    import tarfile
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        item = tarfile.TarInfo('payload')
        item.size = len(payload)
        archive.addfile(item, io.BytesIO(payload))
    return stream.getvalue()


def _plan(tmp_path, windows, old_files):
    home = _home(tmp_path)
    (home / 'tool').write_bytes(b'old')
    (home / 'Tool').write_bytes(b'old')
    cfg = core.Config({'HOME': str(home)}, windows=windows)
    bundle = _bundle()
    members = core.validate_tar(bundle, windows=windows)
    managed = {'files': [{'source': 'payload', 'target': str(home / 'tool')}], 'entries': {}, 'symlinks': []}
    old = {'files': [str(home / name) for name in old_files], 'symlinks': [], 'entries': {}}
    operations = core.build_plan(managed, cfg, members, bundle, old)[2]
    return home, operations


def test_inventory_spelled_in_another_case_is_not_pruned_on_windows(tmp_path):
    home, operations = _plan(tmp_path, True, ['Tool'])
    deletes = [op for op in operations if op['action'] == 'delete']
    assert deletes == [], 'the old inventory spelling is the same file as the desired target on Windows'
    assert [op['path'] for op in operations if op['action'] == 'write'] == [home / 'tool']


def test_inventory_spelled_in_another_case_is_pruned_on_posix(tmp_path):
    home, operations = _plan(tmp_path, False, ['Tool'])
    assert [op['path'] for op in operations if op['action'] == 'delete'] == [home / 'Tool']


def test_exclusive_extras_compare_case_insensitively_on_windows(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'Keep').write_bytes(b'x')
    keep = {str(root / 'keep')}
    assert core.exclusive_extras(root, keep, windows=True) == []
    assert core.exclusive_extras(root, keep) == [root / 'Keep']


def test_exclusive_empty_dirs_compare_case_insensitively_on_windows(tmp_path):
    root = tmp_path / 'root'
    (root / 'Sub').mkdir(parents=True)
    (root / 'Sub' / 'File').write_bytes(b'x')
    deleted = {str(root / 'sub' / 'file')}
    assert core.exclusive_empty_dirs(root, deleted, set(), windows=True) == [root / 'Sub']
    assert core.exclusive_empty_dirs(root, deleted, set()) == []


def test_candidates_skip_owned_paths_in_any_case_on_windows(tmp_path):
    home = _home(tmp_path)
    hooks = home / '.local' / 'bin'
    hooks.mkdir(parents=True)
    (hooks / 'Hook').write_bytes(b'# dotfiles-hooks-registry\n')
    owned = {str(hooks / 'hook')}
    assert core.candidates(core.Config({'HOME': str(home)}, windows=True), owned) == []
    assert [item['path'] for item in core.candidates(core.Config({'HOME': str(home)}, windows=False), owned)] == [str(hooks / 'Hook')]


def test_path_key_is_identity_on_posix_and_folds_case_and_separators_on_windows():
    assert core.path_key(False)('/Home/Example/Tool') == '/Home/Example/Tool'
    assert core.path_key(True)('C:/Users/Example/Tool') == core.path_key(True)('c:\\users\\example\\TOOL')
