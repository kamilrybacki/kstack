"""Round three: durable publication, release swap safety, symlink sources, committed fields. Fixtures only."""
import os
import errno
import hashlib
import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed, status


def header_for(bundle, desired, generation, op='apply'):
    return {'v': 1, 'host': 'main-host', 'op': op, 'generation': generation, 'issued_at': '2026-01-01T00:00:00Z',
            'digest': 'sha256:' + hashlib.sha256(bundle).hexdigest(), 'managed': desired}


def config(client):
    from kstack_apply import core
    return core.Config(dict(client.env))


# --- item 1: pending survives until durability is confirmed ---------------------------------------

def test_pending_is_kept_when_the_journal_rename_is_visible_but_not_durable(client, monkeypatch):
    from kstack_apply import core, storage
    bundle = archive([('payload', 'file', b'one')])
    cfg = config(client)
    real = storage.atomic_write

    def late_failure(path, content, **kwargs):
        real(path, content, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError(errno.EIO, 'directory fsync failed')

    monkeypatch.setattr(storage, 'atomic_write', late_failure)
    with pytest.raises(OSError):
        core.execute(header_for(bundle, managed(client, [('payload', 'tool')]), 1), bundle, cfg, {})
    assert (cfg.state / 'pending.json').exists()
    assert json.loads((cfg.state / 'pending.json').read_text())['id'] in storage.journal_ids(cfg.state)


def test_a_later_run_settles_a_journaled_pending_after_a_successful_sync(client, monkeypatch):
    from kstack_apply import core, storage
    bundle = archive([('payload', 'file', b'one')])
    cfg = config(client)
    real = storage.atomic_write

    def late_failure(path, content, **kwargs):
        real(path, content, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError(errno.EIO, 'directory fsync failed')

    monkeypatch.setattr(storage, 'atomic_write', late_failure)
    with pytest.raises(OSError):
        core.execute(header_for(bundle, managed(client, [('payload', 'tool')]), 1), bundle, cfg, {})
    monkeypatch.setattr(storage, 'atomic_write', real)
    proc, result = client(bundle=bundle, managed=managed(client, [('payload', 'tool')]), generation=2)
    assert proc.returncode == 0, result
    assert not (cfg.state / 'pending.json').exists()
    assert (client.home / 'tool').read_bytes() == b'one'
    assert status(client)[1]['committed_generation'] == 2


@pytest.mark.skipif(os.name == 'nt', reason='directory fsync is a POSIX durability step; Windows cannot open a directory for sync')
def test_settle_keeps_pending_when_the_state_directory_sync_fails(client, monkeypatch):
    from kstack_apply import storage
    cfg = config(client)
    cfg.state.mkdir(parents=True, exist_ok=True)
    (cfg.state / 'journal.jsonl').write_text(json.dumps({'id': 'tx1', 'generation': 1}) + '\n')
    (cfg.state / 'pending.json').write_text(json.dumps({'id': 'tx1'}))
    monkeypatch.setattr(storage.os, 'fsync', lambda fd: (_ for _ in ()).throw(OSError(errno.EIO, 'sync')))
    assert storage.settle(cfg.state) is False
    assert (cfg.state / 'pending.json').exists()


# --- item 2: release swap ----------------------------------------------------------------------------

def pair(tmp_path):
    releases = tmp_path / 'releases'
    release, temporary = releases / 'r', releases / '.extract-x'
    release.mkdir(parents=True)
    temporary.mkdir()
    (release / 'payload').write_bytes(b'old')
    (temporary / 'payload').write_bytes(b'new')
    return releases, release, temporary


def test_exchange_io_error_keeps_the_old_release(tmp_path, monkeypatch):
    from kstack_apply import core
    releases, release, temporary = pair(tmp_path)
    monkeypatch.setattr(core, 'exchange_directories',
                        lambda *a: (_ for _ in ()).throw(OSError(errno.EIO, 'io')))
    with pytest.raises(OSError):
        core.replace_release(release, temporary, releases)
    assert (release / 'payload').read_bytes() == b'old'
    assert not list(releases.glob('.stale-*'))


@pytest.mark.parametrize('number', [errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP])
def test_unsupported_exchange_refuses_the_repair_and_keeps_the_old_release(tmp_path, monkeypatch, number):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    releases, release, temporary = pair(tmp_path)
    monkeypatch.setattr(core, 'exchange_directories',
                        lambda *a: (_ for _ in ()).throw(OSError(number, 'no')))
    with pytest.raises(ProtocolError):
        core.replace_release(release, temporary, releases)
    assert (release / 'payload').read_bytes() == b'old'
    assert (temporary / 'payload').read_bytes() == b'new'
    assert not list(releases.glob('.stale-*'))


@pytest.mark.skipif(os.name == 'nt', reason='release cache repair needs renameat2 RENAME_EXCHANGE (Linux); Windows refuses the repair')
def test_a_failed_publish_through_the_receiver_leaves_a_healthy_host(client, monkeypatch):
    from kstack_apply import core
    first = archive([('payload', 'file', b'one')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    for cached in (client.tmp / 'apply' / 'releases').glob('*/payload'):
        cached.write_bytes(b'damaged cache')
    monkeypatch.setattr(core, 'exchange_directories',
                        lambda *a: (_ for _ in ()).throw(OSError(errno.EIO, 'io')))
    with pytest.raises(OSError):
        core.execute(header_for(first, desired, 2), first, config(client), {})
    monkeypatch.undo()
    assert not list((client.tmp / 'apply' / 'releases').glob('.stale-*'))
    proc, result = client(bundle=first, managed=desired, generation=3)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'one'
    assert all(p.read_bytes() == b'one' for p in (client.tmp / 'apply' / 'releases').glob('*/payload'))
    proc, result = status(client)
    assert proc.returncode == 0 and result['committed_generation'] == 3


# --- item 3: symlink sources inside the archive ---------------------------------------------------------

@pytest.mark.skipif(os.name == 'nt', reason='Windows receivers refuse tar links')
def test_a_symlinked_archive_source_reports_no_drift_until_the_target_changes(client):
    bundle = archive([('real', 'file', b'data'), ('link', tarfile.SYMTYPE, 'real')])
    desired = managed(client, [('link', 'tool')])
    proc, result = client(bundle=bundle, managed=desired, generation=1)
    assert proc.returncode == 0, result
    proc, result = status(client)
    assert result.get('drift') in ([], None) or not result['drift'], result
    (client.home / 'tool').write_bytes(b'edited')
    proc, result = client(op='status', generation=1, bundle=bundle, managed=desired)
    assert result['drift'], result


# --- item 4: apply responses carry the committed identity of the new transaction ---------------

def test_apply_response_reports_the_new_committed_generation_and_identity(client):
    desired = managed(client, [('payload', 'tool')])
    first = archive([('payload', 'file', b'one')])
    second = archive([('payload', 'file', b'two')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    proc, result = client(bundle=second, managed=desired, generation=2)
    assert proc.returncode == 0, result
    after = status(client)[1]
    assert result['committed_generation'] == 2
    assert result['committed_identity'] == after['committed_identity']
    assert result['digest'] == after['digest']


def test_rollback_response_reports_the_restored_committed_state(client):
    desired = managed(client, [('payload', 'tool')])
    first = archive([('payload', 'file', b'one')])
    second = archive([('payload', 'file', b'two')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    before = status(client)[1]
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    proc, result = client(op='rollback', generation=3, bundle=first, managed=desired)
    assert proc.returncode == 0, result
    after = status(client)[1]
    assert result['digest'] == after['digest'] == before['digest']
    assert result['committed_generation'] == after['committed_generation']
    assert result['committed_identity'] == after['committed_identity']


# --- partial F: a genuine legacy journal record has no before_identity -------------------------

def _drop_before_identity(client):
    journal = client.tmp / 'apply' / 'journal.jsonl'
    lines = journal.read_text().splitlines()
    record = json.loads(lines[-1])
    assert 'before_identity' in record
    del record['before_identity']
    lines[-1] = json.dumps(record, sort_keys=True, separators=(',', ':'))
    journal.write_text('\n'.join(lines) + '\n')


def _edited_then_overwritten(client):
    desired = managed(client, [('payload', 'tool')])
    first = archive([('payload', 'file', b'version 1')])
    second = archive([('payload', 'file', b'version 2')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    (client.home / 'tool').write_bytes(b'local edit')
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    return first, desired


def test_rollback_with_an_exact_before_identity_restores_the_snapshot_including_local_edits(client):
    first, desired = _edited_then_overwritten(client)
    proc, result = client('rollback', bundle=first, managed=desired, generation=3)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'local edit'


def test_rollback_over_a_legacy_journal_record_rebuilds_from_the_retained_release_not_the_snapshot(client):
    first, desired = _edited_then_overwritten(client)
    _drop_before_identity(client)
    proc, result = client('rollback', bundle=first, managed=desired, generation=3)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 1'


# --- partial 7: rollback from a third policy with a different digest -----------------------------

def test_rollback_from_a_third_policy_with_a_different_digest_restores_the_requested_one(client):
    one, two, three = (archive([('payload', 'file', content)]) for content in (b'one', b'two', b'three'))
    first = managed(client, [('payload', 'tool')])
    second = managed(client, [('payload', 'tool2')])
    assert client(bundle=one, managed=first, generation=1)[0].returncode == 0
    assert client(bundle=two, managed=second, generation=2)[0].returncode == 0
    assert client(bundle=three, managed=first, generation=3)[0].returncode == 0
    proc, result = client('rollback', bundle=one, managed=first, generation=4)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'one'
    assert not (client.home / 'tool2').exists()
    assert result['digest'] == 'sha256:' + hashlib.sha256(one).hexdigest()


# --- partial 6: receiver interruption and restart under KEEP=1 ------------------------------------

def test_an_interrupted_receiver_restarts_cleanly_with_one_retained_backup(client, monkeypatch):
    from kstack_apply import core, storage
    env = client.tmp / 'config' / 'kstack' / 'env'
    env.write_text(env.read_text() + 'KSTACK_BACKUP_KEEP=1\n')
    desired = managed(client, [('payload', 'tool')])
    for number in (1, 2):
        bundle = archive([('payload', 'file', f'version {number}'.encode())])
        assert client(bundle=bundle, managed=desired, generation=number)[0].returncode == 0
    third = archive([('payload', 'file', b'version 3')])
    real = storage.atomic_write

    def late_failure(path, content, **kwargs):
        real(path, content, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError(errno.EIO, 'directory fsync failed')

    monkeypatch.setattr(storage, 'atomic_write', late_failure)
    with pytest.raises(OSError):
        core.execute(header_for(third, desired, 3), third, config(client), {})
    monkeypatch.undo()
    fourth = archive([('payload', 'file', b'version 4')])
    proc, result = client(bundle=fourth, managed=desired, generation=4)
    assert proc.returncode == 0, result
    state = client.tmp / 'apply'
    assert not (state / 'pending.json').exists()
    assert (client.home / 'tool').read_bytes() == b'version 4'
    for name in ('active', 'last-good'):
        digest = (state / name).read_text().strip()
        assert (state / 'releases' / digest.replace(':', '-')).is_dir(), name
    proc, result = client('rollback', bundle=third, managed=desired, generation=5)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 3'
