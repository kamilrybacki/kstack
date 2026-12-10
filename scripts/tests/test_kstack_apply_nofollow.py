"""A directory swapped for a symlink after validation must not redirect target I/O."""
import os
from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import storage  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs POSIX symlinks, modes or flock; Windows covered by test_kstack_apply_windows.py")

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='dir-fd traversal is POSIX only')


def layout(tmp_path):
    root = tmp_path / 'home' / '.config'
    (root / 'dir').mkdir(parents=True)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'file').write_bytes(b'secret')
    state = tmp_path / 'state'
    state.mkdir()
    return root, outside, state


def swap(root, outside):
    shutil.rmtree(root / 'dir')
    (root / 'dir').symlink_to(outside)


def header():
    return {'op': 'apply', 'generation': 1, 'digest': 'sha256:' + '0' * 64}


def test_write_after_ancestor_swap_fails_closed(tmp_path):
    root, outside, state = layout(tmp_path)
    operation = {'path': root / 'dir' / 'file', 'action': 'file', 'content': b'new', 'mode': 0o600}
    transaction = storage.Transaction(state, header(), [operation])
    transaction.prepare()
    swap(root, outside)
    with pytest.raises(ProtocolError):
        transaction.apply()
    assert (outside / 'file').read_bytes() == b'secret'
    assert sorted(entry.name for entry in outside.iterdir()) == ['file']


def test_delete_after_ancestor_swap_fails_closed(tmp_path):
    root, outside, state = layout(tmp_path)
    (root / 'dir' / 'file').write_bytes(b'old')
    operation = {'path': root / 'dir' / 'file', 'action': 'delete'}
    transaction = storage.Transaction(state, header(), [operation])
    transaction.prepare()
    swap(root, outside)
    with pytest.raises(ProtocolError):
        transaction.apply()
    assert (outside / 'file').read_bytes() == b'secret'


def test_symlink_creation_after_ancestor_swap_fails_closed(tmp_path):
    root, outside, state = layout(tmp_path)
    operation = {'path': root / 'dir' / 'link', 'action': 'symlink', 'target': '/x'}
    transaction = storage.Transaction(state, header(), [operation])
    transaction.prepare()
    swap(root, outside)
    with pytest.raises(ProtocolError):
        transaction.apply()
    assert not os.path.lexists(outside / 'link')


def test_fingerprint_and_snapshot_refuse_a_swapped_ancestor(tmp_path):
    root, outside, state = layout(tmp_path)
    swap(root, outside)
    with pytest.raises(ProtocolError):
        storage.fingerprint(root / 'dir' / 'file')
    with pytest.raises(ProtocolError):
        storage.snapshot(root / 'dir' / 'file', state, state / 'backups' / 'x', 0)
    assert not (state / 'backups').exists()


def test_restore_refuses_a_swapped_ancestor(tmp_path):
    root, outside, state = layout(tmp_path)
    swap(root, outside)
    with pytest.raises(ProtocolError):
        storage.restore(root / 'dir' / 'file', {'kind': 'missing'}, state)
    assert (outside / 'file').read_bytes() == b'secret'


def test_normal_operations_still_work_and_create_parents(tmp_path):
    root, outside, state = layout(tmp_path)
    target = root / 'new' / 'deep' / 'file'
    storage.atomic_write(target, b'ok', mode=0o640)
    assert target.read_bytes() == b'ok' and target.stat().st_mode & 0o777 == 0o640
    assert storage.fingerprint(target)['kind'] == 'file'
    assert storage.fingerprint(root / 'nope' / 'x') == {'kind': 'missing'}
