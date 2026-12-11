"""Round four: committed means committed, descriptor-relative maintenance, status fields. Fixtures only."""
import errno
import json
import os
import stat
import sys
from pathlib import Path

import pytest

import posix_marks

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

@posix_marks.DIR_FSYNC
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


@posix_marks.SYMLINKS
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


@posix_marks.SYMLINKS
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


@posix_marks.SYMLINKS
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


@posix_marks.DIR_FSYNC
def test_status_flags_a_pending_publication_and_keeps_committed_fields_on_the_journal(client, monkeypatch):
    cfg = journaled_but_unsettled(client, monkeypatch)
    reply = status(client)[1]
    last = json.loads((cfg.state / 'journal.jsonl').read_text().splitlines()[-1])
    assert reply['publication_pending'] is True
    assert reply['committed_digest'] == last['digest']
    assert reply['committed_generation'] == last['generation']


@posix_marks.SYMLINKS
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


# --- C1: journal paths must be absolute and normalized ----------------------------------------------------

@pytest.mark.parametrize('recorded', ['relative/tool', 'tool', '/home/example/../example/tool', '/home/example//tool'])
def test_journal_validation_rejects_relative_and_unnormalized_paths(client, recorded):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    cfg = settled_apply(client)
    record = {'generation': 1, 'ops': [{'path': recorded, 'before': {'kind': 'missing'}}]}
    with pytest.raises(ProtocolError, match='absolute and normalized'):
        core.validate_record(cfg, record)


# --- C2: the source is contained before the first lookup ---------------------------------------------------

@posix_marks.SYMLINKS
def test_release_referent_checks_containment_before_any_lookup(tmp_path, monkeypatch):
    from kstack_apply import core, safefs
    release = tmp_path / 'release'
    release.mkdir()
    (tmp_path / 'outside').write_bytes(b'x')
    (release / 'inside').write_bytes(b'y')
    (release / 'hop').symlink_to('../outside')
    looked = []
    real = safefs.lstat
    monkeypatch.setattr(safefs, 'lstat', lambda path: looked.append(Path(path)) or real(path))
    assert core.release_referent(release, release / '..' / 'outside') is None
    assert looked == []
    assert core.release_referent(release, release / 'hop') is None
    assert looked == [release / 'hop']
    assert core.release_referent(release, release / 'inside') == release / 'inside'


# --- C3: drift reads through handles and enforces the byte budget while reading ------------------------

def test_compare_files_stops_inside_the_read_loop_when_the_budget_runs_out(tmp_path):
    from kstack_apply import core
    one, two = tmp_path / 'one', tmp_path / 'two'
    one.write_bytes(b'a' * 100)
    two.write_bytes(b'a' * 100)
    verdict, used = core.compare_files(one, two, 10, chunk=4)
    assert verdict == 'over' and used <= 12
    assert core.compare_files(one, two, 1000, chunk=4) == ('same', 100)
    two.write_bytes(b'a' * 99 + b'b')
    assert core.compare_files(one, two, 1000, chunk=4)[0] == 'different'


@posix_marks.MODES
def test_compare_files_treats_a_mode_difference_as_different(tmp_path):
    from kstack_apply import core
    one, two = tmp_path / 'one', tmp_path / 'two'
    one.write_bytes(b'same')
    two.write_bytes(b'same')
    one.chmod(0o600)
    two.chmod(0o755)
    assert core.compare_files(one, two, 100) == ('different', 0)


def test_drift_reports_incomplete_when_the_byte_budget_is_spent(client):
    from kstack_apply import core, storage
    bundle = archive([('payload', 'file', b'z' * 4096)])
    cfg = config(client)
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    old, active = core.inventory(cfg), storage.read_pointer(cfg.state / 'current')
    assert core.drift(cfg, old, active) == ([], False)
    found, incomplete = core.drift(cfg, old, active, byte_limit=100)
    assert incomplete is True and found == []


# --- T6: interruption at the commit boundary under KEEP=1 keeps exactly one backup -------------------------

def test_interrupt_at_the_commit_boundary_under_keep_one_retains_one_backup(client, monkeypatch):
    from kstack_apply import core, storage
    env = client.tmp / 'config' / 'kstack' / 'env'
    env.write_text(env.read_text() + 'KSTACK_BACKUP_KEEP=1\n')
    desired = managed(client, [('payload', 'tool')])
    for number in (1, 2):
        bundle = archive([('payload', 'file', f'v{number}'.encode())])
        assert client(bundle=bundle, managed=desired, generation=number)[0].returncode == 0
    third = archive([('payload', 'file', b'v3')])
    real = storage.atomic_write

    def late_failure(path, data, **kwargs):
        real(path, data, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError(errno.EIO, 'directory fsync failed')

    monkeypatch.setattr(storage, 'atomic_write', late_failure)
    with pytest.raises(OSError):
        core.execute(header_for(third, desired, 3), third, config(client), {})
    monkeypatch.undo()
    state = client.tmp / 'apply'
    assert (state / 'pending.json').exists()
    fourth = archive([('payload', 'file', b'v4')])
    assert client(bundle=fourth, managed=desired, generation=4)[0].returncode == 0
    last = json.loads((state / 'journal.jsonl').read_text().splitlines()[-1])
    kept = sorted(p.name for p in (state / 'backups').iterdir())
    assert kept == [last['id']]
    assert not (state / 'pending.json').exists()


# --- T7: rollback from a third managed set removes that set's owned target -----------------------------

def test_rollback_from_a_third_managed_set_removes_its_owned_target(client):
    one, two, three = (archive([('payload', 'file', c)]) for c in (b'one', b'two', b'three'))
    first = managed(client, [('payload', 'tool')])
    second = managed(client, [('payload', 'tool2')])
    third = managed(client, [('payload', 'tool3')])
    assert client(bundle=one, managed=first, generation=1)[0].returncode == 0
    assert client(bundle=two, managed=second, generation=2)[0].returncode == 0
    assert client(bundle=three, managed=third, generation=3)[0].returncode == 0
    assert (client.home / 'tool3').read_bytes() == b'three'
    proc, result = client('rollback', bundle=one, managed=first, generation=4)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'one'
    assert not (client.home / 'tool2').exists()
    assert not (client.home / 'tool3').exists()
