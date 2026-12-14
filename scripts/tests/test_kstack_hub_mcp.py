"""Hub side of managed.mcp: builder shapes, bundle gating and the rulesync golden comparison."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_apply import mcp_apply, mcp_json, mcp_resolve  # noqa: E402
from kstack_hub import HubError  # noqa: E402
from kstack_hub.bundle import build_bundle  # noqa: E402
from kstack_hub.mcp import HARNESS_TARGETS, mcp_lists, strip_jsonc  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ISSUED = '2026-01-01T00:00:00Z'
ALL = ['claude', 'codex', 'agy', 'pi', 'opencode']
HOME = Path('/home/example')
ENV = {
    'KSTACK_SPLICEDOCK_URL': 'https://splicedock.example.invalid/mcp',
    'KSTACK_HERDR_MCP_JS': '/opt/herdr/dist/index.js',
    'KSTACK_HERDR_HC': '/opt/bin/hc',
    'KSTACK_HERDR_APP': '/opt/bin/herdr-app',
    'KSTACK_NODE': '/opt/node/bin/node',
}


def profile(harnesses):
    return {'host': 'main-host', 'home': '/home/example', 'harnesses': list(harnesses)}


def resolved(harness, env=ENV, home=HOME):
    variables = mcp_resolve.resolve_vars(env.get, home)
    items = mcp_lists(ROOT, ALL)[harness]
    return {item['name']: mcp_resolve.resolve_item(item, variables) for item in items}


# --- jsonc ----------------------------------------------------------------------------------

def test_strip_jsonc_keeps_urls_and_comment_markers_inside_strings():
    text = '{"a": "http://x//y /* not */", // gone\n "b": [1, 2,], /* gone */ "c": "\\"//"}'
    assert json.loads(strip_jsonc(text)) == {'a': 'http://x//y /* not */', 'b': [1, 2], 'c': '"//'}


def test_strip_jsonc_rejects_an_unterminated_block_comment():
    with pytest.raises(HubError):
        strip_jsonc('{} /* open')


# --- builder -------------------------------------------------------------------------------

def test_lists_cover_exactly_the_four_mcp_harnesses():
    lists = mcp_lists(ROOT, ALL)
    assert tuple(lists) == HARNESS_TARGETS
    for items in lists.values():
        assert [item['name'] for item in items] == ['graft', 'herdr', 'splicedock']


def test_lists_follow_the_profile_harnesses():
    assert list(mcp_lists(ROOT, ['claude', 'pi'])) == ['claude']
    assert mcp_lists(ROOT, ['pi']) == {}


def test_a_repo_without_the_source_yields_nothing(tmp_path):
    assert mcp_lists(tmp_path, ALL) == {}


@pytest.mark.parametrize('text', ['[]', '{"mcpServers": []}', '{'])
def test_a_malformed_source_is_a_hub_error(tmp_path, text):
    (tmp_path / '.rulesync').mkdir()
    (tmp_path / '.rulesync/mcp.jsonc').write_text(text)
    with pytest.raises(HubError):
        mcp_lists(tmp_path, ALL)


def test_an_unsupported_server_needs_a_transform(tmp_path):
    (tmp_path / '.rulesync').mkdir()
    (tmp_path / '.rulesync/mcp.jsonc').write_text('{"mcpServers": {"other": {"type": "http", "url": "x"}}}')
    with pytest.raises(HubError, match='other'):
        mcp_lists(tmp_path, ['claude'])


def test_the_lists_pass_the_receiver_validator():
    assert mcp_apply.check_mcp(mcp_lists(ROOT, ALL))


def test_only_allowlisted_placeholders_and_no_hosts_or_secrets():
    text = json.dumps(mcp_lists(ROOT, ALL))
    assert set(re.findall(r'\$\{([^}]*)\}', text)) <= set(mcp_resolve.ALLOWED)
    assert not re.search(r'https?://|@|secret|password|\bsk-|ghp_', text, re.I)
    # tokens are only ever referenced (env var name / file reference), never carried
    assert 'Bearer {file:~/.config/splicedock/token}' in text


def test_static_server_shapes():
    lists = mcp_lists(ROOT, ALL)
    by = {h: {i['name']: i['spec'] for i in items} for h, items in lists.items()}
    assert by['claude']['graft'] == {'command': 'graft', 'args': ['mcp']}
    assert by['agy']['graft'] == {'command': 'graft', 'args': ['mcp']}
    assert by['codex']['graft'] == {'command': 'graft', 'args': ['mcp']}
    assert by['opencode']['graft'] == {'type': 'local', 'command': ['graft', 'mcp'], 'enabled': True}


def test_a_host_without_herdr_or_splicedock_config_omits_those_servers():
    for harness in HARNESS_TARGETS:
        assert set(resolved(harness, {})) == {'graft', 'herdr', 'splicedock'}
        assert [n for n, spec in resolved(harness, {}).items() if spec] == ['graft']


def test_http_splicedock_without_https_loses_its_auth_keys():
    env = {**ENV, 'KSTACK_SPLICEDOCK_URL': 'http://splicedock.example.invalid/mcp'}
    assert 'bearer_token_env_var' not in resolved('codex', env)['splicedock']
    assert 'headers' not in resolved('opencode', env)['splicedock']


def test_herdr_env_entries_follow_which_vars_are_set():
    env = {k: v for k, v in ENV.items() if k != 'KSTACK_HERDR_APP'}
    assert resolved('claude', env)['herdr']['env'] == {'HERDR_MCP_HC': '/opt/bin/hc'}
    bare = {k: v for k, v in env.items() if k != 'KSTACK_HERDR_HC'}
    assert 'env' not in resolved('claude', bare)['herdr']
    assert 'environment' not in resolved('opencode', bare)['herdr']


# --- golden: what rulesync emits today ---------------------------------------------------------

RULESYNC = ROOT / 'node_modules/.bin/rulesync'
TARGET = {'claude': 'claudecode', 'codex': 'codexcli', 'opencode': 'opencode', 'agy': 'antigravity-cli'}
LIVE = {'claude': '.claude.json', 'codex': '.codex/config.toml',
        'opencode': '.config/opencode/opencode.jsonc', 'agy': '.gemini/config/mcp_config.json'}


def rulesync_servers(tmp_path, harness):
    stage, home = tmp_path / 'stage', tmp_path / 'home'
    shutil.copytree(ROOT / '.rulesync', stage / '.rulesync')
    shutil.copy(ROOT / 'rulesync.jsonc', stage / 'rulesync.jsonc')
    home.mkdir()
    env = {**os.environ, **ENV, 'HOME': str(home), 'XDG_CONFIG_HOME': str(home / '.config'),
           'HOME_DIR': str(stage / 'home')}
    for name in ('SPLICEDOCK_MCP_URL', 'KSTACK_SPLICEDOCK_PROFILE_AGY'):
        env.pop(name, None)
    target = TARGET[harness]
    subprocess.run([sys.executable, str(ROOT / 'scripts/claude-home.py'), 'render-mcp',
                    str(stage / '.rulesync/mcp.jsonc'), target], check=True, env=env, capture_output=True)
    subprocess.run([str(RULESYNC), 'generate', '-g', '--targets', target, '--features', 'mcp'],
                   check=True, cwd=stage, env=env, capture_output=True)
    text = (stage / 'home' / LIVE[harness]).read_text(encoding='utf-8')
    if harness == 'codex':
        tomllib = pytest.importorskip('tomllib')
        return tomllib.loads(text)['mcp_servers']
    key = 'mcp' if harness == 'opencode' else 'mcpServers'
    return mcp_json.read_container(text, key, jsonc=harness == 'opencode')


@pytest.mark.skipif(not RULESYNC.exists() or os.name == 'nt', reason='needs the repo rulesync install')
@pytest.mark.parametrize('harness', HARNESS_TARGETS)
def test_resolved_specs_match_rulesync_output(tmp_path, harness):
    expected = rulesync_servers(tmp_path, harness)
    assert resolved(harness, home=tmp_path / 'home') == expected


# --- bundle ------------------------------------------------------------------------------------

def managed(**kwargs):
    harnesses = kwargs.pop('harnesses', ALL)
    return json.loads(build_bundle(ROOT, profile(harnesses), 1, ISSUED, **kwargs).raw)['managed']


def test_bundle_carries_mcp_only_when_asked():
    assert 'mcp' not in managed()
    assert 'mcp' not in managed(features=[])
    assert managed(features=['mcp-v1'])['mcp'] == mcp_lists(ROOT, ALL)


@pytest.mark.parametrize('op', ['status', 'plan', 'converge', 'apply'])
def test_status_never_carries_mcp(op):
    bundle = build_bundle(ROOT, profile(ALL), 0, ISSUED, op, features=['mcp-v1'])
    header = json.loads(bundle.raw)['managed']
    assert ('mcp' in header) == (op != 'status')


def test_mcp_changes_the_fingerprint_and_identity_but_not_the_digest():
    off = build_bundle(ROOT, profile(ALL), 1, ISSUED).summary
    on = build_bundle(ROOT, profile(ALL), 1, ISSUED, features=['mcp-v1']).summary
    assert off['digest'] == on['digest']
    assert off['fingerprint'] != on['fingerprint'] and off['identity'] != on['identity']
    assert on['mcp']['claude'] == ['graft', 'herdr', 'splicedock'] and off['mcp'] == {}


def test_a_pi_only_profile_gets_no_mcp_section():
    assert 'mcp' not in managed(harnesses=['pi'], features=['mcp-v1'])


def test_the_header_stays_deterministic():
    one = build_bundle(ROOT, profile(ALL), 1, ISSUED, features=['mcp-v1'])
    two = build_bundle(ROOT, profile(ALL), 1, ISSUED, features=['mcp-v1'])
    assert one.raw == two.raw and one.summary == two.summary
