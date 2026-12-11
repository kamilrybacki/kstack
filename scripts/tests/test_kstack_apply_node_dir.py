"""KSTACK_NODE_DIR from the kstack env file reaches the plugin reconcile. Fixtures only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import client  # noqa: F401  (client is a fixture)


def _env_file(client):
    home = Path(client.env['HOME'])
    config_home = Path(client.env.get('XDG_CONFIG_HOME') or home / '.config')
    path = config_home / 'kstack/env'
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _captured_env(client, monkeypatch):
    from kstack_apply import core, plugins
    seen = {}

    def fake(desired, home, state, *, env, windows):
        seen.update(env)
        return {'execute': True, 'plan': [], 'results': [], 'version_ahead': [], 'drift': []}

    monkeypatch.setattr(plugins, 'reconcile', fake)
    core.run_plugins(core.Config(dict(client.env)), {'execute': True}, False)
    return seen


def test_node_dir_from_env_file_is_passed_to_plugins(client, monkeypatch):
    path = _env_file(client)
    existing = path.read_text() if path.exists() else ''
    path.write_text(existing + 'KSTACK_NODE_DIR=/opt/example-node/bin\n')
    assert _captured_env(client, monkeypatch)['KSTACK_NODE_DIR'] == '/opt/example-node/bin'


def test_relative_node_dir_is_dropped(client, monkeypatch):
    path = _env_file(client)
    existing = path.read_text() if path.exists() else ''
    path.write_text(existing + 'KSTACK_NODE_DIR=node/bin\n')
    assert 'KSTACK_NODE_DIR' not in _captured_env(client, monkeypatch)
