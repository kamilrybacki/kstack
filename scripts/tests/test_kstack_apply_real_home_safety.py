"""Real-HOME safety: a fleet apply must never touch credentials, sessions or history. Fixtures only."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client, entry  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed

FIXTURES = {
    '.claude/.credentials.json': b'{"fake":"claude-credentials"}',
    '.claude.json': b'{"fake":"claude-state"}',
    '.claude/projects/x.jsonl': b'{"fake":"project transcript"}\n',
    '.claude/history.jsonl': b'{"fake":"history"}\n',
    '.codex/auth.json': b'{"fake":"codex-auth"}',
    '.codex/sessions/x': b'fake codex session',
}


def seed(home):
    for name, data in FIXTURES.items():
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return {name: (home / name).stat().st_ino for name in FIXTURES}


def assert_untouched(home, inodes):
    for name, data in FIXTURES.items():
        path = home / name
        assert path.is_file() and not path.is_symlink(), name
        assert path.read_bytes() == data, name
        assert path.stat().st_ino == inodes[name], name


def fleet_desired(client):
    desired = managed(
        client,
        [('agent', '.claude/agents/a.md'), ('skill', '.codex/skills/s/SKILL.md')],
        exclusive=['.claude/agents', '.codex/skills'],
    )
    desired['entries'] = {'claude': [entry()], 'codex': [entry()]}
    return desired


def test_exclusive_apply_for_claude_and_codex_leaves_credentials_and_history_intact(client):
    inodes = seed(client.home)
    (client.home / '.claude/agents').mkdir()
    (client.home / '.claude/agents/stale.md').write_bytes(b'stale agent')
    (client.home / '.codex/skills').mkdir()
    (client.home / '.codex/skills/stale').write_bytes(b'stale skill')
    bundle = archive([('agent', 'file', b'agent'), ('skill', 'file', b'skill')])
    proc, result = client(bundle=bundle, managed=fleet_desired(client))
    assert proc.returncode == 0, result
    assert (client.home / '.claude/agents/a.md').read_bytes() == b'agent'
    assert not (client.home / '.claude/agents/stale.md').exists()
    assert not (client.home / '.codex/skills/stale').exists()
    assert_untouched(client.home, inodes)
    proc, result = client(bundle=bundle, managed=fleet_desired(client), generation=2)
    assert proc.returncode == 0, result
    assert_untouched(client.home, inodes)


def test_settings_merge_keeps_unknown_user_keys_and_user_hooks(client):
    inodes = seed(client.home)
    claude = client.home / '.claude/settings.json'
    claude.write_text(json.dumps({'user_key': {'nested': 1}, 'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'mine'}]}]}}))
    codex = client.home / '.codex/hooks.json'
    codex.write_text(json.dumps({'user_key': 2, 'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'codex-mine'}]}]}}))
    proc, result = client(bundle=archive([('agent', 'file', b'a'), ('skill', 'file', b's')]), managed=fleet_desired(client))
    assert proc.returncode == 0, result
    merged = json.loads(claude.read_text())
    assert merged['user_key'] == {'nested': 1} and 'mine' in claude.read_text()
    merged = json.loads(codex.read_text())
    assert merged['user_key'] == 2 and 'codex-mine' in codex.read_text()
    assert_untouched(client.home, inodes)


@pytest.mark.parametrize('target', [
    '.claude', '.codex', '.claude/projects', '.claude/sessions', '.codex/sessions', '.claude/.credentials.json',
    '.claude.json', '.codex/auth.json', '.claude/history.jsonl', '.ssh', '.',
])
def test_protected_paths_cannot_be_made_exclusive(client, target):
    inodes = seed(client.home)
    desired = managed(client, [('agent', '.claude/agents/a.md')], exclusive=[target])
    if target == '.':
        desired['exclusive'] = [str(client.home)]
    proc, result = client(bundle=archive([('agent', 'file', b'a')]), managed=desired)
    assert proc.returncode != 0 and not result['ok'], result
    assert_untouched(client.home, inodes)
    assert not (client.home / '.claude/agents/a.md').exists()


@pytest.mark.parametrize('target', [
    '.claude/.credentials.json', '.claude.json', '.claude/projects/x.jsonl', '.claude/history.jsonl',
    '.codex/auth.json', '.codex/sessions/x', '.codex/sessions/new',
])
def test_protected_paths_cannot_be_file_targets(client, target):
    inodes = seed(client.home)
    desired = managed(client, [('payload', target)])
    proc, result = client(bundle=archive([('payload', 'file', b'overwrite')]), managed=desired)
    assert proc.returncode != 0 and not result['ok'], result
    assert_untouched(client.home, inodes)
    assert not (client.home / '.codex/sessions/new').exists()


@pytest.mark.skipif(os.name == 'nt', reason='stub CLIs are shebang scripts; Windows cannot exec them (PATHEXT resolution is covered by the which tests)')
def test_plugin_sync_leaves_credentials_history_and_plugin_data_intact(client):
    from test_kstack_apply_plugins_integration import desired as plugin_desired, plugins as plugin_value, stubs
    inodes = seed(client.home)
    data = client.home / '.claude/plugins/data/a-mkt/keep.txt'
    data.parent.mkdir(parents=True)
    data.write_bytes(b'plugin data')
    env, log = stubs(client)
    proc, result = client(bundle=archive([]), managed=plugin_desired(plugin_value()), extra_env=env)
    assert proc.returncode == 0, result
    assert_untouched(client.home, inodes)
    assert data.read_bytes() == b'plugin data'
    for line in log.read_text().splitlines():
        assert 'configure' not in line and 'uninstall' not in line or '--keep-data' in line
