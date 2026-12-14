"""KSTACK_HUB_OWNS_HOOKS: the hub receiver becomes the only writer of the agy, pi and opencode hook files."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = {'hooks': [{
    'id': 'x', 'event': 'stop', 'harnesses': ['claude', 'codex', 'agy', 'pi', 'opencode'],
    'command': '$HOME/bin/x --provider {harness}', 'timeout_sec': 5,
}]}
FOREIGN_AGY = {'user-hook': {'Stop': [{'type': 'command', 'command': 'echo hi', 'timeout': 1}]}}


def env_for(tmp_path, *, env=None, env_file=None):
    cfg = tmp_path / 'cfg'
    (cfg / 'kstack').mkdir(parents=True, exist_ok=True)
    if env_file is not None:
        (cfg / 'kstack' / 'env').write_bytes(env_file.encode('utf-8'))
    run_env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'XDG_', 'PI_'))}
    run_env.update(HOME=str(tmp_path / 'home'), USERPROFILE=str(tmp_path / 'home'),
                   XDG_CONFIG_HOME=str(cfg), XDG_STATE_HOME=str(tmp_path / 'state'))
    run_env.update(env or {})
    return run_env


def sync(tmp_path, *args, env=None, env_file=None, check=True):
    (tmp_path / 'registry.json').write_bytes(json.dumps(REGISTRY).encode('utf-8'))
    (tmp_path / 'home').mkdir(exist_ok=True)
    return subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'hooks-sync.py'), '--registry', str(tmp_path / 'registry.json'),
         '--home', str(tmp_path / 'home'), *args],
        env=env_for(tmp_path, env=env, env_file=env_file), capture_output=True, text=True, check=check)


def files(tmp_path):
    home = tmp_path / 'home'
    return {'agy': home / '.gemini/config/hooks.json', 'pi': home / '.pi/agent/extensions/hooks-registry.ts',
            'opencode': tmp_path / 'cfg/opencode/plugin/hooks-registry.js', 'codex': home / '.codex/hooks.json',
            'claude': home / '.claude/settings.json'}


def test_without_the_flag_hooks_sync_writes_every_target(tmp_path):
    sync(tmp_path)
    assert all(path.exists() for path in files(tmp_path).values())


@pytest.mark.parametrize('how', [{'env': {'KSTACK_HUB_OWNS_HOOKS': '1'}}, {'env_file': 'KSTACK_HUB_OWNS_HOOKS=1\n'}])
def test_flag_skips_agy_pi_and_opencode_but_not_claude_or_codex(tmp_path, how):
    out = sync(tmp_path, **how)
    paths = files(tmp_path)
    assert not paths['agy'].exists() and not paths['pi'].exists() and not paths['opencode'].exists()
    assert paths['codex'].exists() and paths['claude'].exists()
    assert 'hub' in out.stdout


@pytest.mark.parametrize('value', ['0', '', 'yes', 'true'])
def test_only_the_literal_1_turns_hook_ownership_on(tmp_path, value):
    sync(tmp_path, env={'KSTACK_HUB_OWNS_HOOKS': value})
    assert files(tmp_path)['pi'].exists()


def test_the_hub_writer_flag_does_not_imply_hook_ownership(tmp_path):
    sync(tmp_path, env={'KSTACK_PLUGINS_WRITER': 'hub'})
    paths = files(tmp_path)
    assert paths['pi'].exists() and paths['agy'].exists() and not paths['claude'].exists()


def test_hook_flag_leaves_existing_hub_written_files_untouched(tmp_path):
    sync(tmp_path)
    paths = files(tmp_path)
    for name in ('agy', 'pi', 'opencode'):
        paths[name].write_bytes(paths[name].read_bytes() + (b'\n' if name == 'agy' else b'// hub\n'))
    before = {name: paths[name].read_bytes() for name in ('agy', 'pi', 'opencode')}
    sync(tmp_path, env={'KSTACK_HUB_OWNS_HOOKS': '1'})
    assert {name: paths[name].read_bytes() for name in before} == before


def test_flag_makes_check_ignore_the_hub_owned_targets(tmp_path):
    sync(tmp_path)
    paths = files(tmp_path)
    paths['pi'].write_bytes(b'// drifted\n')
    drifted = sync(tmp_path, '--check', check=False)
    assert drifted.returncode == 1 and 'pi' in drifted.stdout
    clean = sync(tmp_path, '--check', env={'KSTACK_HUB_OWNS_HOOKS': '1'}, check=False)
    assert clean.returncode == 0, clean.stdout


def test_flag_skips_remove_for_hub_owned_targets_too(tmp_path):
    sync(tmp_path)
    paths = files(tmp_path)
    sync(tmp_path, '--remove', env={'KSTACK_HUB_OWNS_HOOKS': '1'})
    assert paths['pi'].exists() and paths['opencode'].exists()
    assert 'x' in json.loads(paths['agy'].read_text(encoding='utf-8'))


def test_flag_keeps_the_managed_agy_ids_across_runs(tmp_path):
    sync(tmp_path)
    state = tmp_path / 'state/dotfiles-hooks-registry/managed.json'
    before = json.loads(state.read_text(encoding='utf-8'))['agy']
    assert before == ['x']
    sync(tmp_path, env={'KSTACK_HUB_OWNS_HOOKS': '1'})
    assert json.loads(state.read_text(encoding='utf-8'))['agy'] == before


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
@pytest.mark.parametrize('env,expected', [({}, False), ({'KSTACK_HUB_OWNS_HOOKS': '1'}, True),
                                          ({'KSTACK_HUB_OWNS_HOOKS': 'yes'}, False),
                                          ({'KSTACK_HUB_OWNS_MCP': '1'}, False)])
def test_shell_helper_matches_the_python_flag(tmp_path, env, expected):
    proc = subprocess.run(['bash', '-c', '. scripts/lib/host-tools.sh; hub_owns_hooks'], cwd=ROOT,
                          env=env_for(tmp_path, env=env), capture_output=True, text=True)
    assert (proc.returncode == 0) is expected


def test_env_example_documents_the_flag():
    example = (ROOT / 'config' / 'kstack.env.example').read_text(encoding='utf-8')
    assert '#KSTACK_HUB_OWNS_HOOKS=1' in example


def test_bundle_todo_mentions_the_flag():
    assert 'KSTACK_HUB_OWNS_HOOKS' in (ROOT / 'hub' / 'bundle.json').read_text(encoding='utf-8')
