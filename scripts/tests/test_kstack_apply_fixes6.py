"""Round six: Splicedock owns .claude/skills, and the known limitations are closed. Fixtures only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed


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
