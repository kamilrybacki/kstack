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


# The rollback block pairs the journal record's operations with freshly planned merges and finds the inventory
# operation by comparison key. The journal may spell a path in another case than the plan does.

def _merges(home):
    return [{'action': 'merge', 'path': home / '.Claude' / 'Settings.json'},
            {'action': 'write', 'path': home / 'tool'}]


def test_rollback_merge_matches_a_journal_path_in_another_case_on_windows(tmp_path):
    home = _home(tmp_path)
    fresh = core.merges_by_key(_merges(home), True)
    assert list(fresh) == [core.path_key(True)(str(home / '.claude' / 'settings.json'))], 'only merges are indexed'
    taken = core.take_merge(fresh, home / '.claude' / 'settings.json', True)
    assert taken is not None and taken['path'] == home / '.Claude' / 'Settings.json'
    assert fresh == {}, 'a matched merge is consumed so it is not appended a second time'


def test_rollback_merge_does_not_match_a_journal_path_in_another_case_on_posix(tmp_path):
    home = _home(tmp_path)
    fresh = core.merges_by_key(_merges(home), False)
    assert core.take_merge(fresh, home / '.claude' / 'settings.json', False) is None
    assert len(fresh) == 1, 'the differently spelled merge stays pending'
    assert core.take_merge(fresh, home / '.Claude' / 'Settings.json', False) is not None


def test_rollback_inventory_operation_is_found_in_another_case_on_windows(tmp_path):
    state = tmp_path / 'State'
    ops = [{'path': str(state / 'generation')}, {'path': str(tmp_path / 'state' / 'INVENTORY.json'), 'marker': 1}]
    assert core.find_op(ops, state / 'inventory.json', True) is ops[1]
    assert core.find_op(ops, state / 'inventory.json', False) is None


def test_rollback_inventory_operation_is_found_with_mixed_separators_on_windows():
    ops = [{'path': 'C:\\Users\\Example\\State\\inventory.json'}]
    assert core.find_op(ops, 'c:/users/example/state/INVENTORY.json', True) is ops[0]
    assert core.find_op(ops, 'c:/users/example/state/INVENTORY.json', False) is None
