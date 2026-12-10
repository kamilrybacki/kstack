"""Round four: committed means committed, descriptor-relative maintenance, status fields. Fixtures only."""
import errno
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed, status
from test_kstack_apply_fixes3 import config, header_for


def journaled_but_unsettled(client, monkeypatch, content=b'one'):
    """Apply once with a journal write whose directory sync fails after the rename became visible."""
    from kstack_apply import core, storage
    bundle = archive([('payload', 'file', content)])
    cfg = config(client)
    real = storage.atomic_write

    def late_failure(path, data, **kwargs):
        real(path, data, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError(errno.EIO, 'directory fsync failed')

    monkeypatch.setattr(storage, 'atomic_write', late_failure)
    with pytest.raises(OSError):
        core.execute(header_for(bundle, managed(client, [('payload', 'tool')]), 1), bundle, cfg, {})
    monkeypatch.setattr(storage, 'atomic_write', real)
    assert (cfg.state / 'pending.json').exists()
    return cfg


def fail_first_directory_sync(monkeypatch):
    from kstack_apply import storage
    real = os.fsync
    calls = []

    def flaky(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not calls:
            calls.append(fd)
            raise OSError(errno.EIO, 'directory sync failed')
        return real(fd)

    monkeypatch.setattr(storage.os, 'fsync', flaky)
    return calls


# --- H1: a visible journal record is committed; recover never undoes it ---------------------------------

def test_recover_never_undoes_a_journaled_record_when_the_settle_sync_fails(client, monkeypatch):
    from kstack_apply import core, storage
    cfg = journaled_but_unsettled(client, monkeypatch)
    assert (client.home / 'tool').read_bytes() == b'one'
    calls = fail_first_directory_sync(monkeypatch)
    with pytest.raises(Exception):
        core.execute({'op': 'recover'}, b'', cfg, {})
    assert calls, 'the settle directory sync was never reached'
    assert (cfg.state / 'pending.json').exists()
    assert (client.home / 'tool').read_bytes() == b'one'
    assert not (cfg.state / 'recovered.json').exists()
    monkeypatch.undo()
    result = {}
    core.execute({'op': 'recover'}, b'', cfg, result)
    assert not (cfg.state / 'pending.json').exists()
    assert 'error' not in result


# --- H2: maintenance runs through descriptors; an ancestor swap never reaches outside the state dir ---------

def settled_apply(client, content=b'one'):
    from kstack_apply import core
    bundle = archive([('payload', 'file', content)])
    cfg = config(client)
    core.execute(header_for(bundle, managed(client, [('payload', 'tool')]), 1), bundle, cfg, {})
    return cfg


def outside_victim(client):
    outside = client.tmp / 'outside'
    (outside / 'victim').mkdir(parents=True)
    (outside / 'victim' / 'keep.txt').write_text('precious')
    (outside / 'loose.txt').write_text('precious')
    return outside


def swap_for_symlink(directory, outside):
    directory.mkdir(exist_ok=True)
    moved = directory.with_name(directory.name + '.moved')
    directory.rename(moved)
    directory.symlink_to(outside, target_is_directory=True)


def assert_untouched(outside):
    assert (outside / 'victim' / 'keep.txt').read_text() == 'precious'
    assert (outside / 'loose.txt').read_text() == 'precious'
    assert sorted(p.name for p in outside.iterdir()) == ['loose.txt', 'victim']


def test_gc_does_not_follow_a_releases_directory_swapped_after_validation(client, monkeypatch):
    from kstack_apply import core
    cfg = settled_apply(client)
    outside = outside_victim(client)
    real = core.pinned_by_transactions

    def swapping(arg):
        value = real(arg)
        swap_for_symlink(cfg.state / 'releases', outside)
        return value

    monkeypatch.setattr(core, 'pinned_by_transactions', swapping)
    try:
        core.gc_releases(cfg)
    except Exception:
        pass
    assert_untouched(outside)


def test_backup_prune_does_not_follow_a_backups_directory_swapped_after_validation(client, monkeypatch):
    from kstack_apply import core, storage
    cfg = settled_apply(client)
    outside = outside_victim(client)
    real = storage.settle

    def swapping(state):
        value = real(state)
        swap_for_symlink(cfg.state / 'backups', outside)
        return value

    monkeypatch.setattr(storage, 'settle', swapping)
    try:
        core.prune_backups(cfg)
    except Exception:
        pass
    assert_untouched(outside)


def test_pointer_update_does_not_follow_a_state_directory_swapped_after_validation(client, monkeypatch):
    from kstack_apply import storage
    cfg = settled_apply(client)
    outside = client.tmp / 'outside-state'
    outside.mkdir()
    real = storage.release_name
    state = cfg.state

    def swapping(digest):
        value = real(digest)
        if not state.is_symlink():
            swap_for_symlink(state, outside)
        return value

    monkeypatch.setattr(storage, 'release_name', swapping)
    try:
        storage.set_pointer(state / 'current', 'sha256:' + 'a' * 64)
    except Exception:
        pass
    assert list(outside.iterdir()) == []


# --- M2: committed fields come from the journal tail; the pointer is reported apart ---------------------

def test_status_reports_committed_fields_from_the_journal_and_the_pointer_apart(client):
    cfg = settled_apply(client)
    reply = status(client)[1]
    last = json.loads((cfg.state / 'journal.jsonl').read_text().splitlines()[-1])
    assert reply['committed_generation'] == last['generation']
    assert reply['committed_digest'] == last['digest']
    assert reply['committed_identity'] == last['identity']
    assert reply['active_pointer_digest'] == last['digest']
    assert reply['publication_pending'] is False


def test_status_flags_a_pending_publication_and_keeps_committed_fields_on_the_journal(client, monkeypatch):
    cfg = journaled_but_unsettled(client, monkeypatch)
    reply = status(client)[1]
    last = json.loads((cfg.state / 'journal.jsonl').read_text().splitlines()[-1])
    assert reply['publication_pending'] is True
    assert reply['committed_digest'] == last['digest']
    assert reply['committed_generation'] == last['generation']


def test_status_reports_a_pointer_that_disagrees_with_the_journal(client):
    cfg = settled_apply(client)
    pointer = cfg.state / 'current'
    pointer.unlink()
    pointer.symlink_to('releases/sha256-' + '0' * 64)
    reply = status(client)[1]
    last = json.loads((cfg.state / 'journal.jsonl').read_text().splitlines()[-1])
    assert reply['committed_digest'] == last['digest']
    assert reply['active_pointer_digest'] != last['digest']
    assert reply['publication_pending'] is True
