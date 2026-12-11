"""kstack-hub bundle: managed.plugins and the gated authoritative settings keys."""
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_hub import HubError
from kstack_hub.bundle import build_bundle
from hub_fixtures import PI_ONLY_MANIFEST

SHA = 'a' * 40
MANIFEST = {
    'version': 1,
    'claude': {
        'marketplaces': {'example-market': {'repo': 'example/market'}, 'bundled-market': {'implicit': True}},
        'plugins': {
            'alpha@example-market': {'enabled': True, 'version': '1.2.3', 'sha': SHA},
            'beta@bundled-market': {'enabled': False, 'version': '0.1.0', 'sha': ''},
        },
    },
    'codex': {
        'marketplaces': {'openai-curated': {'implicit': True}},
        'plugins': {'gamma@openai-curated': {'enabled': True}},
    },
    'npm': {'optimaizr': {'version': '0.10.1', 'bin': ['optimaizr']}},
}
HOOKS = {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': '$HOME/.claude/hooks/x.sh'}]}]}
SETTINGS = {'enabledPlugins': {'stale@x': True}, 'hooks': HOOKS, 'model': 'example'}


def profile(*harnesses):
    return {'host': 'main-host', 'home': '/home/example', 'harnesses': list(harnesses)}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text))


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    write(root / 'pi/extensions/router.ts', 'export {}\n')
    write(root / 'hub/bundle.json', PI_ONLY_MANIFEST.decode() if isinstance(PI_ONLY_MANIFEST, bytes) else PI_ONLY_MANIFEST)
    write(root / 'hooks/registry.json', {'version': 1, 'hooks': []})
    write(root / 'plugins/manifest.json', MANIFEST)
    write(root / 'claude-home/settings.json', SETTINGS)
    return root


def managed(repo, *harnesses, op='apply', plugins=False, generation=1):
    bundle = build_bundle(repo, profile(*harnesses), generation, '2026-01-01T00:00:00Z', op, plugins=plugins)
    return json.loads(bundle.raw)['managed'], bundle


def test_no_manifest_means_no_plugins_block(repo):
    (repo / 'plugins/manifest.json').unlink()
    block, _ = managed(repo, 'claude', 'pi')
    assert 'plugins' not in block


def test_plugins_block_carries_manifest_and_execute_flag(repo):
    block, _ = managed(repo, 'claude', 'codex', 'pi')
    assert block['plugins'] == {'manifest': MANIFEST, 'execute': False}
    block, _ = managed(repo, 'claude', 'codex', 'pi', plugins=True)
    assert block['plugins']['execute'] is True


def test_manifest_is_filtered_by_profile_harnesses(repo):
    block, _ = managed(repo, 'claude', 'pi')
    assert set(block['plugins']['manifest']) == {'version', 'claude', 'npm'}
    block, _ = managed(repo, 'codex')
    assert set(block['plugins']['manifest']) == {'version', 'codex', 'npm'}


def test_pi_only_profile_gets_no_plugins(repo):
    block, _ = managed(repo, 'pi')
    assert 'plugins' not in block
    assert 'settings' not in block


def test_execute_flag_changes_identity_and_fingerprint(repo):
    _, off = managed(repo, 'claude')
    _, on = managed(repo, 'claude', plugins=True)
    assert off.summary['digest'] == on.summary['digest']
    assert off.summary['identity'] != on.summary['identity']
    assert off.summary['fingerprint'] != on.summary['fingerprint']


def test_manifest_change_changes_identity(repo):
    _, before = managed(repo, 'claude')
    changed = copy.deepcopy(MANIFEST)
    changed['claude']['plugins']['alpha@example-market']['version'] = '1.2.4'
    write(repo / 'plugins/manifest.json', changed)
    _, after = managed(repo, 'claude')
    assert before.summary['identity'] != after.summary['identity']


def test_invalid_manifest_is_a_hub_error(repo):
    bad = copy.deepcopy(MANIFEST)
    bad['claude']['plugins']['alpha@example-market']['installPath'] = '/home/example/.claude/plugins/alpha'
    write(repo / 'plugins/manifest.json', bad)
    with pytest.raises(HubError):
        managed(repo, 'claude')


def test_unreadable_manifest_is_a_hub_error(repo):
    write(repo / 'plugins/manifest.json', '{not json')
    with pytest.raises(HubError):
        managed(repo, 'claude')


def test_settings_keys_gated_by_flag(repo):
    off, _ = managed(repo, 'claude')
    assert 'settings' not in off  # flag off: the additive merge on the host stays in charge of hooks
    on, _ = managed(repo, 'claude', plugins=True)
    keys = on['settings']['claude']['keys']
    assert set(keys) == {'hooks', 'enabledPlugins', 'extraKnownMarketplaces'}
    assert on['settings']['claude']['mode'] == 'keys'


def test_enabled_plugins_and_marketplaces_derive_from_manifest(repo):
    on, _ = managed(repo, 'claude', plugins=True)
    keys = on['settings']['claude']['keys']
    assert keys['enabledPlugins'] == {'alpha@example-market': True, 'beta@bundled-market': False}
    # the stale value in claude-home/settings.json never reaches the host; implicit marketplaces are not listed
    assert keys['extraKnownMarketplaces'] == {'example-market': {'source': {'source': 'github', 'repo': 'example/market'}}}


def test_hooks_are_sent_without_the_flag_and_only_for_claude(repo):
    block, _ = managed(repo, 'codex', 'pi', plugins=True)
    assert 'settings' not in block


def test_no_settings_file_and_no_flag_means_no_settings_block(repo):
    (repo / 'claude-home/settings.json').unlink()
    off, _ = managed(repo, 'claude')
    assert 'settings' not in off
    on, _ = managed(repo, 'claude', plugins=True)
    assert set(on['settings']['claude']['keys']) == {'enabledPlugins', 'extraKnownMarketplaces'}


def test_plan_op_renders_a_read_only_bundle_with_the_plan_op(repo):
    block, bundle = managed(repo, 'claude', op='plan', generation=0, plugins=True)
    assert json.loads(bundle.raw)['op'] == 'plan'
    assert block['plugins']['execute'] is True
    assert bundle.summary['op'] == 'plan'


def test_status_op_stays_empty(repo):
    block, _ = managed(repo, 'claude', op='status', generation=0, plugins=True)
    assert block == {'entries': {}, 'files': [], 'symlinks': []}


def test_unknown_op_is_rejected(repo):
    with pytest.raises(HubError, match='apply, status, plan or converge'):
        managed(repo, 'claude', op='rollback')


def test_exclusive_hooks_dir_is_gated_by_the_flag(repo):
    write(repo / 'hub/bundle.json', {'version': 1, 'files': [
        {'root': 'claude-home/hooks', 'target': '.claude/hooks', 'pattern': '*.sh', 'harness': 'claude', 'mode': 'exclusive'},
        {'root': 'claude-home/rules', 'target': '.claude/rules', 'pattern': '*.md', 'harness': 'claude', 'mode': 'exclusive'}],
        'symlinks': []})
    write(repo / 'claude-home/hooks/x.sh', '#!/bin/sh\n')
    write(repo / 'claude-home/rules/r.md', 'rule\n')
    off, _ = managed(repo, 'claude')
    on, _ = managed(repo, 'claude', plugins=True)
    assert off['exclusive'] == ['.claude/rules']  # rules predate the flag and stay exclusive
    assert on['exclusive'] == ['.claude/hooks', '.claude/rules']


def test_flag_changes_identity_so_the_host_converges(repo):
    _, off = managed(repo, 'claude')
    _, on = managed(repo, 'claude', plugins=True)
    assert off.summary['identity'] != on.summary['identity']


def _hooks_repo(repo):
    write(repo / 'claude-home/hooks/x.sh', '#!/bin/sh\n')
    manifest = json.loads(PI_ONLY_MANIFEST)
    manifest['files'].append({'root': 'claude-home/hooks', 'pattern': '*.sh', 'recursive': False,
                              'target': '.claude/hooks', 'harness': 'claude', 'os': 'posix', 'mode': 'exclusive'})
    write(repo / 'hub/bundle.json', manifest)


def _managed_for(repo, os_name, plugins=True):
    prof = {**profile('claude', 'pi'), 'os': os_name}
    bundle = build_bundle(repo, prof, 1, '2026-01-01T00:00:00Z', 'apply', plugins=plugins)
    return json.loads(bundle.raw)['managed']


def test_posix_host_gets_hooks_and_an_exclusive_hooks_dir_with_the_flag(repo):
    _hooks_repo(repo)
    block = _managed_for(repo, 'posix')
    assert block['settings']['claude']['keys']['hooks'] == HOOKS
    assert '.claude/hooks' in block['exclusive']


def test_windows_host_gets_no_hooks_key_and_no_exclusive_hooks_dir_even_with_the_flag(repo):
    _hooks_repo(repo)
    block = _managed_for(repo, 'windows')
    keys = block['settings']['claude']['keys']
    assert 'hooks' not in keys
    assert '.claude/hooks' not in block.get('exclusive', [])
    assert keys['enabledPlugins'] and keys['extraKnownMarketplaces']  # plugins still apply
    assert block['plugins']['execute'] is True
