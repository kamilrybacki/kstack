"""Storage contracts: platform injection and interrupted transaction recovery."""
import io
import json
import os
from pathlib import Path
import sys
import tarfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import __main__ as receiver


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith(('SSH_', 'KSTACK_')):
            monkeypatch.delenv(key)
    for key, name in [('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'), ('XDG_STATE_HOME', 'state')]:
        path = tmp_path / name
        path.mkdir()
        monkeypatch.setenv(key, str(path))
    return tmp_path


@pytest.mark.parametrize('windows', [False, True])
def test_pointer_swap_modes(isolated, windows):
    from kstack_apply.storage import set_pointer, read_pointer
    pointer = isolated / 'current'
    set_pointer(pointer, 'sha256:' + '1' * 64, windows=windows)
    set_pointer(pointer, 'sha256:' + '2' * 64, windows=windows)
    assert read_pointer(pointer, windows=windows) == 'sha256:' + '2' * 64
    assert pointer.is_symlink() is (not windows)
    assert not list(isolated.glob('*.tmp*'))


@pytest.mark.parametrize('windows', [
    pytest.param(False, marks=pytest.mark.skipif(os.name == 'nt', reason='POSIX lock uses fcntl')), True])
def test_lock_contention_is_clean(isolated, windows):
    from kstack_apply.storage import ApplyLock
    with ApplyLock(isolated, windows=windows):
        with pytest.raises(Exception) as error:
            with ApplyLock(isolated, windows=windows):
                pytest.fail('must not acquire twice')
        assert error.value.code == 'locked'
    with ApplyLock(isolated, windows=windows):
        pass


def test_windows_stale_lock_and_unverifiable_lock(isolated):
    from kstack_apply.storage import ApplyLock
    path = isolated / 'apply.lock'
    path.write_text(json.dumps({'pid': 2147483647}))
    with ApplyLock(isolated, windows=True):
        assert json.loads(path.read_text())['pid'] == os.getpid()
    path.write_text('broken lock')
    with pytest.raises(Exception) as error:
        with ApplyLock(isolated, windows=True):
            pass
    assert error.value.code == 'locked'


def test_tar_caps_before_extract(isolated):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        item = tarfile.TarInfo('payload')
        item.size = 4
        archive.addfile(item, io.BytesIO(b'data'))
    with pytest.raises(receiver.UnsafeTar):
        receiver.validate_tar(stream.getvalue(), max_members=0)
    with pytest.raises(receiver.UnsafeTar):
        receiver.validate_tar(stream.getvalue(), max_size=3)


def test_structured_command_quoting(isolated):
    from kstack_apply.merge import render_command
    import shlex
    entry = {'program': 'tool name', 'args': ['a; touch marker', '$(false)', "a'b", ''], 'fail_open': False}
    assert shlex.split(render_command(entry, windows=False)) == [entry['program']] + entry['args']
    command = render_command(entry, windows=True)
    import base64
    script = base64.b64decode(command.split()[-1]).decode('utf-16le')
    assert "& 'tool name' 'a; touch marker'" in script
    assert "'a''b'" in script
    assert not (isolated / 'marker').exists()


def test_provisional_transaction_recover_restores_before_state(isolated, monkeypatch):
    from kstack_apply import core, storage
    cfg = core.Config(dict(os.environ, KSTACK_HOST_ID='main-host'))
    target = isolated / 'home/tool'
    bundle = io.BytesIO()
    with tarfile.open(fileobj=bundle, mode='w') as archive:
        member = tarfile.TarInfo('payload')
        member.size = 3
        archive.addfile(member, io.BytesIO(b'new'))
    data = bundle.getvalue()
    import hashlib
    header = {'v': 1, 'host': 'main-host', 'op': 'apply', 'generation': 7,
              'issued_at': '2026-01-01T00:00:00Z', 'digest': 'sha256:' + hashlib.sha256(data).hexdigest(),
              'managed': {'files': [{'source': 'payload', 'target': str(target)}], 'entries': {}, 'symlinks': []}}
    real_replace = storage.atomic_write
    def interrupted(path, content, **kwargs):
        if Path(path) == target:
            real_replace(path, content, **kwargs)
            raise KeyboardInterrupt('simulated power loss')
        return real_replace(path, content, **kwargs)
    monkeypatch.setattr(storage, 'atomic_write', interrupted)
    with pytest.raises(KeyboardInterrupt):
        core.execute(header, data, cfg, {})
    assert target.read_bytes() == b'new'
    assert (cfg.state / 'pending.json').exists()
    monkeypatch.setattr(storage, 'atomic_write', real_replace)
    core.execute(dict(header, op='recover'), b'', cfg, {})
    assert not target.exists()
    assert not (cfg.state / 'pending.json').exists()
    assert int((cfg.state / 'generation').read_text()) >= 7


def test_recover_does_not_undo_previous_committed_apply_on_retry(isolated):
    from kstack_apply import core, storage

    cfg = core.Config(dict(os.environ, KSTACK_HOST_ID='main-host'))
    first = {'op': 'apply', 'generation': 1, 'digest': 'sha256:' + '1' * 64}
    second = {'op': 'apply', 'generation': 2, 'digest': 'sha256:' + '2' * 64}
    storage.Transaction(cfg.state, first, []).apply()
    storage.Transaction(cfg.state, second, []).prepare()

    core.execute({'op': 'recover'}, b'', cfg, {})
    core.execute({'op': 'recover'}, b'', cfg, {})

    assert storage.read_pointer(cfg.state / 'current') == first['digest']
    assert storage.generation(cfg.state) == 2


def test_recover_finishes_pending_cleanup_after_interruption(isolated, monkeypatch):
    from kstack_apply import core, storage

    cfg = core.Config(dict(os.environ, KSTACK_HOST_ID='main-host'))
    header = {'op': 'apply', 'generation': 1, 'digest': 'sha256:' + '1' * 64}
    storage.Transaction(cfg.state, header, []).prepare()
    pending = cfg.state / 'pending.json'
    from kstack_apply import safefs
    original_remove = safefs.remove_tree

    def interrupt_cleanup(path, *args, **kwargs):
        if Path(path) == pending:
            raise KeyboardInterrupt('simulated interruption after recovery marker')
        return original_remove(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(safefs, 'remove_tree', interrupt_cleanup)
        with pytest.raises(KeyboardInterrupt):
            core.execute({'op': 'recover'}, b'', cfg, {})

    core.execute({'op': 'recover'}, b'', cfg, {})
    assert not pending.exists()
    assert storage.generation(cfg.state) == 1


def test_journal_commit_replaces_records_atomically(isolated, monkeypatch):
    from kstack_apply import storage

    journal = isolated / 'journal.jsonl'
    previous = b'{"generation":1}\n'
    journal.write_bytes(previous)
    header = {'op': 'apply', 'generation': 2, 'digest': 'sha256:' + '2' * 64}
    transaction = storage.Transaction(isolated, header, [])
    original_replace = os.replace

    def interrupt_commit(source, target, **kwargs):
        if target in (journal, journal.name):
            raise KeyboardInterrupt('simulated interruption before journal replacement')
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(os, 'replace', interrupt_commit)
    with pytest.raises(KeyboardInterrupt):
        transaction.apply()

    assert journal.read_bytes() == previous
    assert (isolated / 'pending.json').exists()


def test_pending_staging_can_recover_before_first_target_write(isolated, monkeypatch):
    from kstack_apply import core
    import hashlib
    cfg = core.Config(dict(os.environ, KSTACK_HOST_ID='main-host'))
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w'):
        pass
    bundle = stream.getvalue()
    header = {'op': 'apply', 'generation': 5, 'digest': 'sha256:' + hashlib.sha256(bundle).hexdigest(),
              'managed': {'files': [], 'entries': {}, 'symlinks': []}}
    def interrupted(*args):
        raise KeyboardInterrupt('simulated crash during extraction')
    monkeypatch.setattr(core, 'extract_tar', interrupted)
    with pytest.raises(KeyboardInterrupt):
        core.execute(header, bundle, cfg, {})
    assert (cfg.state / 'pending.json').exists()
    assert (cfg.state / 'staged').read_text().strip() == header['digest']
    core.execute(dict(header, op='recover'), b'', cfg, {})
    assert not (cfg.state / 'current').exists()
    assert not (cfg.state / 'pending.json').exists()
    assert (cfg.state / 'generation').read_text() == '5'


def test_current_pointer_cannot_name_an_external_location(isolated):
    from kstack_apply.storage import read_pointer
    pointer = isolated / 'current'
    pointer.symlink_to(isolated / ('sha256-' + '1' * 64))
    with pytest.raises(receiver.ProtocolError):
        read_pointer(pointer, windows=False)


def _commit_then_crash(state, header, operations, monkeypatch):
    """Run a transaction whose pending file cannot be removed: a crash after the journal append."""
    from kstack_apply import storage
    transaction = storage.Transaction(state, header, operations)

    def crash(_state):
        raise OSError('simulated crash after journal append')
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'clear_pending', crash)
        with pytest.raises(OSError):
            transaction.apply()
    return transaction.record


def test_crash_after_journal_append_keeps_the_commit(isolated, monkeypatch):
    from kstack_apply import storage
    state = isolated / 'apply'
    target = isolated / 'home' / 'tool'
    digest = 'sha256:' + 'a' * 64
    header = {'op': 'apply', 'generation': 1, 'digest': digest}
    operations = [{'path': target, 'action': 'write', 'content': b'new', 'mode': 0o600}]
    record = _commit_then_crash(state, header, operations, monkeypatch)
    assert target.read_bytes() == b'new'
    assert (state / 'pending.json').exists()
    assert record['id'] in storage.journal_ids(state)
    storage.settle(state)
    assert not (state / 'pending.json').exists()
    assert target.read_bytes() == b'new'
    assert storage.read_pointer(state / 'current') == digest
    assert not (state / 'recovered.json').exists()


def test_settle_leaves_an_uncommitted_pending_alone(isolated):
    from kstack_apply import storage
    state = isolated / 'apply'
    header = {'op': 'apply', 'generation': 1, 'digest': 'sha256:' + 'b' * 64}
    storage.Transaction(state, header, []).prepare()
    storage.settle(state)
    assert (state / 'pending.json').exists()


def test_error_after_journal_publication_keeps_the_commit(isolated, monkeypatch):
    from kstack_apply import storage
    state = isolated / 'apply'
    target = isolated / 'home' / 'tool'
    digest = 'sha256:' + 'b' * 64
    header = {'op': 'apply', 'generation': 1, 'digest': digest}
    operations = [{'path': target, 'action': 'write', 'content': b'new', 'mode': 0o600}]
    real = storage.atomic_write

    def publish_then_fail(path, content, **kwargs):
        real(path, content, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError('directory fsync failed after replace')
    monkeypatch.setattr(storage, 'atomic_write', publish_then_fail)
    transaction = storage.Transaction(state, header, operations)
    with pytest.raises(OSError):
        transaction.apply()
    assert transaction.record['id'] in storage.journal_ids(state)
    assert target.read_bytes() == b'new'
    assert (state / 'pending.json').exists()
    assert not (state / 'recovered.json').exists()
    assert storage.settle(state)
    assert storage.read_pointer(state / 'current') == digest
