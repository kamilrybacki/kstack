"""claude-home.py and agents-sync.sh when the hub is the plugin writer."""
import json
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts' / 'lib'))


@pytest.fixture
def home_mod(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    monkeypatch.delenv('KSTACK_PLUGINS_WRITER', raising=False)
    (tmp_path / 'kstack').mkdir()
    loader = SourceFileLoader('claude_home_plugins', str(ROOT / 'scripts' / 'claude-home.py'))
    mod = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    mod.env_file = tmp_path / 'kstack' / 'env'
    return mod


def test_local_is_the_default_writer(home_mod):
    assert home_mod.plugins_writer() == 'local'


def test_hub_writer_comes_from_the_kstack_env_file(home_mod):
    home_mod.env_file.write_text('KSTACK_PLUGINS_WRITER=hub\n')
    assert home_mod.plugins_writer() == 'hub'


def test_unknown_writer_value_falls_back_to_local(home_mod):
    home_mod.env_file.write_text('KSTACK_PLUGINS_WRITER=whatever\n')
    assert home_mod.plugins_writer() == 'local'


def test_local_writer_still_merges_plugin_keys(home_mod):
    merged = home_mod.merged_settings({})
    assert merged['enabledPlugins'] and merged['extraKnownMarketplaces']


def test_hub_writer_leaves_the_plugin_keys_to_the_hub(home_mod):
    home_mod.env_file.write_text('KSTACK_PLUGINS_WRITER=hub\n')
    current = {'enabledPlugins': {'x@y': True}, 'extraKnownMarketplaces': {'y': {'source': 'z'}}}
    merged = home_mod.merged_settings(current)
    assert merged['enabledPlugins'] == {'x@y': True}
    assert merged['extraKnownMarketplaces'] == {'y': {'source': 'z'}}
    assert 'enabledPlugins' not in home_mod.merged_settings({})
    assert 'extraKnownMarketplaces' not in home_mod.merged_settings({})


def test_npm_pin_reads_the_committed_manifest(home_mod):
    manifest = json.loads((ROOT / 'plugins/manifest.json').read_text())
    assert home_mod.npm_pin('optimaizr') == manifest['npm']['optimaizr']['version']


def test_npm_pin_rejects_unknown_packages(home_mod):
    with pytest.raises(SystemExit):
        home_mod.npm_pin('not-in-manifest')


def test_agents_sync_takes_plugins_and_pin_from_the_manifest():
    script = (ROOT / 'scripts/agents-sync.sh').read_text()
    assert 'OPTIMAIZR_VERSION="0.10.1"' not in script
    assert 'claude-home.py npm-pin optimaizr' in script
    assert 'claude-home.py plugins-writer' in script
    # the claude plugin writes sit behind the hub-writer check
    assert script.index('plugins-writer') < script.index('claude plugin install')
