"""hooks-sync.py and jev/register_hooks.py leave ~/.claude/settings.json hooks to the hub."""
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
    'command': '$HOME/bin/x --provider {harness}', 'timeout_sec': 5,
}]}


def run(script: Path, tmp_path: Path, writer: str | None, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'XDG_'))}
    env.update(HOME=str(tmp_path / 'home'), USERPROFILE=str(tmp_path / 'home'), XDG_CONFIG_HOME=str(tmp_path / 'cfg'),
               XDG_STATE_HOME=str(tmp_path / 'state'))
    if writer:
        env['KSTACK_PLUGINS_WRITER'] = writer
    return subprocess.run([sys.executable, str(script), *args], env=env, capture_output=True, text=True, check=check)


@pytest.fixture
def home(tmp_path):
    (tmp_path / 'home' / '.claude').mkdir(parents=True)
    (tmp_path / 'home' / '.codex').mkdir(parents=True)
    (tmp_path / 'home' / '.claude' / 'settings.json').write_text(json.dumps({'hooks': CUSTOM}))
    (tmp_path / 'home' / '.codex' / 'hooks.json').write_text(json.dumps({'hooks': CUSTOM}))
    (tmp_path / 'registry.json').write_text(json.dumps(REGISTRY))
    return tmp_path


def claude_hooks(tmp_path: Path) -> dict:
    return json.loads((tmp_path / 'home' / '.claude' / 'settings.json').read_text())['hooks']


def codex_hooks(tmp_path: Path) -> dict:
    return json.loads((tmp_path / 'home' / '.codex' / 'hooks.json').read_text())['hooks']


def hooks_sync(tmp_path: Path, writer: str | None) -> subprocess.CompletedProcess:
    return run(ROOT / 'scripts' / 'hooks-sync.py', tmp_path, writer,
               '--registry', str(tmp_path / 'registry.json'), '--home', str(tmp_path / 'home'))


def test_hooks_sync_local_writes_claude_settings(home):
    hooks_sync(home, None)
    assert len(claude_hooks(home)['Stop']) == 2


def test_hooks_sync_hub_writer_skips_claude_but_still_syncs_codex(home):
    out = hooks_sync(home, 'hub')
    assert claude_hooks(home) == CUSTOM
    assert len(codex_hooks(home)['Stop']) == 2
    assert 'claude' in out.stdout and 'hub' in out.stdout


def test_hooks_sync_hub_writer_check_does_not_report_claude_drift(home):
    out = run(ROOT / 'scripts' / 'hooks-sync.py', home, 'hub', '--registry', str(home / 'registry.json'),
              '--home', str(home / 'home'), '--check', check=False)  # codex still drifts: exit 1
    assert 'claude: would update' not in out.stdout
    assert 'codex: would update' in out.stdout


def jev(tmp_path: Path, writer: str | None) -> None:
    run(ROOT / 'jev' / 'register_hooks.py', tmp_path, writer)


def test_jev_local_registers_in_claude(home):
    jev(home, None)
    assert 'UserPromptSubmit' in claude_hooks(home)


def test_jev_hub_writer_skips_claude_but_still_registers_codex(home):
    jev(home, 'hub')
    assert claude_hooks(home) == CUSTOM
    assert 'UserPromptSubmit' in codex_hooks(home)
