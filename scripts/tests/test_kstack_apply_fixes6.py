"""Round six: Splicedock owns .claude/skills, and the known limitations are closed. Fixtures only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed, status
from test_kstack_apply_fixes3 import config
import os

pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs POSIX symlinks, modes or flock; Windows covered by test_kstack_apply_windows.py")


def manifest_with(target, mode='file'):
    item = {'root': 'src', 'pattern': '*', 'target': target, 'recursive': True, 'mode': mode}
    return {'version': 1, 'files': [item], 'symlinks': []}


@pytest.mark.parametrize('target,mode', [
    ('.claude/skills', 'file'), ('.claude/skills/x', 'file'), ('.claude/skills/x/y', 'exclusive'),
    ('.claude/skills', 'exclusive'), ('.claude', 'exclusive'),
])
def test_the_hub_refuses_manifest_targets_in_or_above_claude_skills(target, mode):
    from kstack_hub.manifest import HubError, validate_manifest
    with pytest.raises(HubError):
        validate_manifest(manifest_with(target, mode))


def test_the_hub_still_accepts_other_claude_targets():
    from kstack_hub.manifest import validate_manifest
    validate_manifest(manifest_with('.claude/agents', 'exclusive'))
    validate_manifest(manifest_with('.claude/CLAUDE.md'))
    validate_manifest(manifest_with('.claude/skills-extra/x'))


@pytest.mark.parametrize('target', ['.claude/skills/x', '.claude/skills'])
def test_the_receiver_refuses_file_targets_in_claude_skills(client, target):
    desired = managed(client, [('payload', target)])
    proc, result = client(bundle=archive([('payload', 'file', b'x')]), managed=desired)
    assert proc.returncode != 0 and result['error']['code'] == 'invalid_request'
    assert not (client.home / target).exists()


@pytest.mark.parametrize('root', ['.claude', '.claude/skills'])
def test_the_receiver_refuses_exclusive_roots_at_or_above_claude_skills(client, root):
    skill = client.home / '.claude/skills/foo'
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b'splicedock')
    desired = managed(client, [('payload', '.local/share/kstack/keep')], exclusive=[root])
    proc, result = client(bundle=archive([('payload', 'file', b'x')]), managed=desired)
    assert proc.returncode != 0 and result['error']['code'] == 'invalid_request'
    assert skill.read_bytes() == b'splicedock'


def test_a_legacy_inventory_entry_under_claude_skills_is_never_pruned_or_fatal(client):
    bundle = archive([('payload', 'file', b'one')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=bundle, managed=desired, generation=1)[0].returncode == 0
    state = client.tmp / 'apply'
    skills = client.home / '.claude/skills'
    skills.mkdir(parents=True)
    planted = skills / 'foo'
    planted.symlink_to(client.home / 'tool')
    inventory = json.loads((state / 'inventory.json').read_text())
    inventory['symlinks'].append(str(planted))
    (state / 'inventory.json').write_text(json.dumps(inventory))
    proc, result = client(bundle=archive([('payload', 'file', b'two')]), managed=desired, generation=2)
    assert proc.returncode == 0, result
    assert planted.is_symlink() and planted.resolve() == (client.home / 'tool').resolve()
    assert str(planted) not in json.loads((state / 'inventory.json').read_text())['symlinks']


# --- L1: settle runs every step against one state directory descriptor ---------------------------------

@pytest.fixture(params=['exchange available', 'exchange unavailable'])
def exchange(request, monkeypatch):
    if request.param == 'exchange unavailable':
        import errno
        from kstack_apply import core

        def unsupported(first, second):
            raise OSError(errno.ENOSYS, 'renameat2 unavailable')

        monkeypatch.setattr(core, 'exchange_directories', unsupported)
    return request.param


def test_settle_finishes_on_the_directory_it_opened_when_the_state_path_is_swapped(client, monkeypatch, exchange):
    import os
    import stat
    from kstack_apply import core
    from test_kstack_apply_fixes4 import journaled_but_unsettled, swap_for_symlink
    cfg = journaled_but_unsettled(client, monkeypatch)
    outside = client.tmp / 'outside-state'
    outside.mkdir()
    decoy = outside / 'pending.json'
    decoy.write_text('precious')
    real = os.fsync
    swapped = []

    def swapping(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not swapped:
            swapped.append(fd)
            swap_for_symlink(cfg.state, outside)
        return real(fd)

    monkeypatch.setattr(os, 'fsync', swapping)
    try:
        core.execute({'op': 'recover'}, b'', cfg, {})
    except Exception:
        pass
    assert swapped, 'the settle directory sync was never reached'
    assert decoy.read_text() == 'precious'
    assert sorted(p.name for p in outside.iterdir()) == ['pending.json']
    assert not (cfg.state.with_name(cfg.state.name + '.moved') / 'pending.json').exists()


# --- L2: committed fields are the journal tail, also after recover and rollback ------------------------

def tail(cfg):
    lines = (cfg.state / 'journal.jsonl').read_text().splitlines()
    return json.loads([line for line in lines if line.strip()][-1])


def assert_status_is_the_journal_tail(client, cfg):
    from test_kstack_apply_authoritative import status
    reply = status(client)[1]
    last = tail(cfg)
    assert reply['committed_generation'] == last['generation']
    assert reply['committed_identity'] == last.get('identity')
    assert reply['committed_digest'] == last['digest']


def test_status_after_recover_matches_the_journal_tail(client):
    from test_kstack_apply_fixes3 import config, header_for
    from kstack_apply import core
    cfg = config(client)
    for generation, content in ((1, b'one'), (2, b'two')):
        bundle = archive([('payload', 'file', content)])
        core.execute(header_for(bundle, managed(client, [('payload', 'tool')]), generation), bundle, cfg, {})
    proc, out = client('recover', unsigned=True)
    assert out['ok'], out
    assert tail(cfg).get('recovers'), 'recover did not journal a record'
    assert_status_is_the_journal_tail(client, cfg)
    assert out['committed_generation'] == tail(cfg)['generation']


def test_status_after_rollback_matches_the_journal_tail(client):
    from test_kstack_apply_fixes3 import config
    cfg = config(client)
    first = archive([('payload', 'file', b'one')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    second = archive([('payload', 'file', b'two')])
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    proc, out = client('rollback', bundle=first, managed=desired, generation=3)
    assert proc.returncode == 0, out
    assert tail(cfg)['op'] == 'rollback'
    assert_status_is_the_journal_tail(client, cfg)


# --- L3: no member may be written through a symlinked parent component ---------------------------------

def test_an_archive_with_a_symlink_member_as_the_parent_of_another_member_is_rejected(client):
    outside = client.tmp / 'outside'
    outside.mkdir()
    bundle = archive([('a', b'2', str(outside)), ('a/x', 'file', b'planted')])
    proc, result = client(bundle=bundle, managed=managed(client, [('a/x', 'tool')]), generation=1)
    assert proc.returncode != 0 and not result['ok'], result
    assert not (outside / 'x').exists()


def test_an_archive_with_a_relative_symlink_parent_is_rejected(client):
    bundle = archive([('real', b'5', ''), ('a', b'2', 'real'), ('a/x', 'file', b'planted')])
    proc, result = client(bundle=bundle, managed=managed(client, [('a/x', 'tool')]), generation=1)
    assert proc.returncode != 0 and not result['ok'], result
    assert not (client.home / 'tool').exists()


def test_a_parent_directory_that_is_a_symlink_on_disk_is_refused(client):
    outside = client.tmp / 'outside'
    outside.mkdir()
    (client.home / 'dir').symlink_to(outside)
    bundle = archive([('payload', 'file', b'planted')])
    proc, result = client(bundle=bundle, managed=managed(client, [('payload', 'dir/tool')]), generation=1)
    assert proc.returncode != 0 and not result['ok'], result
    assert not (outside / 'tool').exists()


def test_a_managed_symlink_under_a_symlinked_parent_on_disk_is_refused(client):
    outside = client.tmp / 'outside'
    outside.mkdir()
    (client.home / 'dir').symlink_to(outside)
    bundle = archive([('link', b'2', 'payload'), ('payload', 'file', b'x')])
    desired = managed(client, [('payload', 'plain')])
    desired['symlinks'] = [{'source': 'link', 'target': str(client.home / 'dir/link')}]
    proc, result = client(bundle=bundle, managed=desired, generation=1)
    assert proc.returncode != 0 and not result['ok'], result
    assert not (outside / 'link').exists() and not (client.home / 'plain').exists()


# --- L4: drift stops reading at the byte budget -------------------------------------------------------------

def test_drift_reads_no_bytes_after_the_budget_is_spent(client, monkeypatch):
    from kstack_apply import core, safefs, storage
    names = ['one', 'two', 'three', 'four']
    bundle = archive([(name, 'file', name.encode() * 2000) for name in names])
    cfg = config(client)
    desired = managed(client, [(name, 'tool' + name) for name in names])
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    old, active = core.inventory(cfg), storage.read_pointer(cfg.state / 'current')
    budget, counts = 12000, {'bytes': 0}
    real = safefs.open_regular

    class Counting:
        def __init__(self, handle):
            self.handle = handle

        def read(self, size=-1):
            data = self.handle.read(size)
            counts['bytes'] += len(data)
            return data

        def __getattr__(self, name):
            return getattr(self.handle, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

    monkeypatch.setattr(core, 'open_regular', lambda path: Counting(real(path)))
    core.drift(cfg, old, active, byte_limit=budget)
    assert counts['bytes'] <= 2 * budget
    counts['bytes'] = 0
    found, incomplete, unchecked = core.drift_scan(cfg, old, active, byte_limit=budget)
    assert counts['bytes'] <= 2 * budget
    assert incomplete is True and len(unchecked) >= 2
    counts['bytes'] = 0
    core.drift(cfg, old, active, byte_limit=0)
    assert counts['bytes'] == 0


def test_status_reports_drift_as_complete_when_nothing_was_left_unchecked(client):
    bundle = archive([('payload', 'file', b'z' * 4096)])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    result = status(client)[1]
    assert result['drift_complete'] is True and result['drift_unchecked'] == []


# --- L5: an interrupt before the journal fsync completes, injected through the receiver ---------------------

def _interrupted_apply(client, monkeypatch, visible):
    from kstack_apply import core, storage
    from test_kstack_apply_fixes3 import header_for

    class Crash(BaseException):
        """Stands in for a killed process: no except Exception handler runs."""

    desired = managed(client, [('payload', 'tool')])
    first = archive([('payload', 'file', b'v1')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    second = archive([('payload', 'file', b'v2')])
    real = storage.atomic_write

    def interrupted(path, data, **kwargs):
        if Path(path).name != 'journal.jsonl':
            return real(path, data, **kwargs)
        if visible:
            real(path, data, **kwargs)
        raise Crash()

    monkeypatch.setattr(storage, 'atomic_write', interrupted)
    with pytest.raises(Crash):
        core.execute(header_for(second, desired, 2), second, config(client), {})
    monkeypatch.undo()
    assert (client.tmp / 'apply' / 'pending.json').exists()
    assert (client.home / 'tool').read_bytes() == b'v2'
    return client('recover', unsigned=True)


def test_recover_restores_the_previous_release_when_the_commit_record_is_not_visible(client, monkeypatch):
    proc, result = _interrupted_apply(client, monkeypatch, visible=False)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'v1'
    assert result['committed_generation'] == 1


def test_recover_keeps_the_apply_when_the_commit_record_is_visible(client, monkeypatch):
    proc, result = _interrupted_apply(client, monkeypatch, visible=True)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'v2'
    assert result['committed_generation'] == 2
