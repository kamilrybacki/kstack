"""KSTACK_PLUGINS_WRITER=hub: hooks-sync leaves ~/.codex/hooks.json to the hub, as it does ~/.claude/settings.json."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CUSTOM = {'Stop': [{'hooks': [{'type': 'command', 'command': '/opt/other-tool/stop.sh'}]}]}
REGISTRY = {'hooks': [{
    'id': 'x', 'event': 'stop', 'harnesses': ['claude', 'codex'],
    'command': '$HOME/bin/x --provider {harness}', 'timeout_sec': 5, 'fail_open': True,
}]}
HOW = [{'env': {'KSTACK_PLUGINS_WRITER': 'hub'}}, {'env_file': 'KSTACK_PLUGINS_WRITER=hub\n'}]


def sync(tmp_path, *args, env=None, env_file=None, check=True):
    cfg = tmp_path / 'cfg'
    (cfg / 'kstack').mkdir(parents=True, exist_ok=True)
    if env_file is not None:
        (cfg / 'kstack' / 'env').write_bytes(env_file.encode('utf-8'))
    (tmp_path / 'registry.json').write_text(json.dumps(REGISTRY))
    run_env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'XDG_', 'PI_'))}
    run_env.update(HOME=str(tmp_path / 'home'), USERPROFILE=str(tmp_path / 'home'),
                   XDG_CONFIG_HOME=str(cfg), XDG_STATE_HOME=str(tmp_path / 'state'), **(env or {}))
    return subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'hooks-sync.py'), '--registry', str(tmp_path / 'registry.json'),
         '--home', str(tmp_path / 'home'), *args],
        env=run_env, capture_output=True, text=True, check=check)


@pytest.fixture
def codex(tmp_path):
    path = tmp_path / 'home' / '.codex' / 'hooks.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'hooks': CUSTOM}))
    return path


def state(tmp_path):
    return json.loads((tmp_path / 'state/dotfiles-hooks-registry/managed.json').read_text(encoding='utf-8'))


def test_without_the_flag_codex_is_written(tmp_path, codex):
    sync(tmp_path)
    assert len(json.loads(codex.read_text())['hooks']['Stop']) == 2
    assert state(tmp_path)['codex'] == ['$HOME/bin/x --provider codex'.replace('$HOME', str(tmp_path / 'home'))]


@pytest.mark.parametrize('how', HOW)
def test_hub_writer_leaves_codex_hooks_untouched(tmp_path, codex, how):
    before = codex.read_bytes()
    out = sync(tmp_path, **how)
    assert codex.read_bytes() == before
    assert not list(codex.parent.glob('hooks.json.*'))  # no backup written either
    assert 'codex' in out.stdout and 'hub' in out.stdout


@pytest.mark.parametrize('how', HOW)
def test_hub_writer_creates_no_codex_file(tmp_path, how):
    sync(tmp_path, **how)
    assert not (tmp_path / 'home' / '.codex' / 'hooks.json').exists()


@pytest.mark.parametrize('how', HOW)
def test_hub_writer_check_ignores_codex(tmp_path, codex, how):
    out = sync(tmp_path, '--check', **how, check=False)
    assert 'codex: would update' not in out.stdout
    assert 'claude: would update' not in out.stdout
    assert 'codex: hub is the writer' in out.stdout


@pytest.mark.parametrize('how', HOW)
def test_hub_writer_remove_leaves_codex_alone(tmp_path, codex, how):
    sync(tmp_path)  # local write first, so there is something to remove
    written = codex.read_bytes()
    sync(tmp_path, '--remove', **how)
    assert codex.read_bytes() == written


@pytest.mark.parametrize('how', HOW)
def test_hub_writer_carries_the_codex_state_forward(tmp_path, codex, how):
    sync(tmp_path)
    before = state(tmp_path)['codex']
    assert before
    sync(tmp_path, **how)
    assert state(tmp_path)['codex'] == before
    sync(tmp_path, '--remove', **how)
    assert state(tmp_path)['codex'] == before


def test_hub_writer_check_exits_clean_when_only_codex_would_drift(tmp_path, codex):
    # the hook-ownership flag takes agy/pi/opencode out too, so a drifting codex file is the only difference
    out = sync(tmp_path, '--check', env={'KSTACK_PLUGINS_WRITER': 'hub', 'KSTACK_HUB_OWNS_HOOKS': '1'}, check=False)
    assert out.returncode == 0, out.stdout


def test_env_example_says_the_hub_writer_covers_codex_hooks():
    example = (ROOT / 'config' / 'kstack.env.example').read_text(encoding='utf-8')
    assert 'codex hooks stay a local write' not in example
    assert 'codex' in example.split('#KSTACK_PLUGINS_WRITER=hub')[0].rsplit('\n\n', 1)[-1]
