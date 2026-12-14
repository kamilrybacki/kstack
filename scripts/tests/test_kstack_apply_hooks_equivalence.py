"""hub render -> receiver adapters produce what scripts/hooks-sync.py writes locally."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'scripts/tests'))

import posix_marks  # noqa: E402
from kstack_apply import adapters, generated  # noqa: E402
from kstack_hub.hooks import render_entries  # noqa: E402

REGISTRY_PATH = ROOT / 'hooks/registry.json'
EXTRA_HOOKS = [
    {'id': 'grouped-tool', 'event': 'pre_tool_use', 'harnesses': ['agy', 'pi', 'opencode'],
     'command': '$HOME/bin/guard --provider {harness}', 'timeout_sec': 7, 'fail_open': False, 'matcher': 'Bash'},
    {'id': 'start-flat', 'event': 'session_start', 'harnesses': ['agy', 'pi', 'opencode'],
     'command': '$HOME/bin/start', 'timeout_sec': 2, 'fail_open': True},
]


def run_sync(tmp_path: Path, registry: dict) -> Path:
    home = tmp_path / 'home'
    home.mkdir()
    reg = tmp_path / 'registry.json'
    reg.write_text(json.dumps(registry))
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'XDG_'))}
    env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(tmp_path / 'cfg'),
               XDG_STATE_HOME=str(tmp_path / 'state'))
    subprocess.run([sys.executable, str(ROOT / 'scripts/hooks-sync.py'), '--registry', str(reg), '--home', str(home)],
                   env=env, capture_output=True, text=True, check=True)
    return home


def receiver_view(registry: dict, home: Path) -> dict:
    entries, _ = render_entries(registry, ['agy', 'pi', 'opencode'], str(home), f'{home}/Code/kstack',
                                features=['hooks-v2'])
    return entries


def check(tmp_path: Path, registry: dict) -> None:
    home = run_sync(tmp_path, registry)
    entries = receiver_view(registry, home)
    pi = (home / '.pi/agent/extensions/hooks-registry.ts').read_text(encoding='utf-8')
    opencode = (tmp_path / 'cfg/opencode/plugin/hooks-registry.js').read_text(encoding='utf-8')
    agy_path = home / '.gemini/config/hooks.json'
    assert generated.render_pi(adapters.generated_hooks(entries['pi'], windows=False)) == pi
    assert generated.render_opencode(adapters.generated_hooks(entries['opencode'], windows=False)) == opencode
    text, ids = adapters.merge_agy('', entries['agy'], set(), windows=False)
    if entries['agy']:
        assert text == agy_path.read_text(encoding='utf-8')
    else:  # neither side creates the file when there is nothing to put in it
        assert not agy_path.exists()
    assert ids == [e['id'] for e in entries['agy']]


@posix_marks.LOCAL_SYNC
def test_repository_registry_matches_local_sync(tmp_path):
    check(tmp_path, json.loads(REGISTRY_PATH.read_text(encoding='utf-8')))


@posix_marks.LOCAL_SYNC
def test_grouped_flat_and_matcher_hooks_match_local_sync(tmp_path):
    registry = json.loads(REGISTRY_PATH.read_text(encoding='utf-8'))
    registry['hooks'] = registry['hooks'] + EXTRA_HOOKS
    check(tmp_path, registry)


def test_empty_registry_matches_local_sync(tmp_path):
    check(tmp_path, {'version': 1, 'hooks': []})
