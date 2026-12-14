"""managed.mcp placeholder allowlist: validation, resolution, equivalence with claude-home.py."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'scripts' / 'lib'))

from kstack_apply import mcp_resolve  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

HOME = Path('/home/user') if sys.platform != 'win32' else Path('C:/Users/user')
EDGE = 'https://mcp.example.invalid/mcp'


def lookup_from(values):
    return lambda name: values.get(name)


def variables(values=None, home=HOME):
    return mcp_resolve.resolve_vars(lookup_from(values or {}), home)


def item(spec, **kw):
    return {'name': 'srv', 'spec': spec, 'requires': [], 'optional': [], 'https_only': [], **kw}


# --- variables --------------------------------------------------------------

def test_unset_everything_gives_defaults_only():
    got = variables()
    assert got['KSTACK_NODE'] == 'node'
    assert got['HOME'] == str(HOME)
    assert got['KSTACK_SPLICEDOCK_MCP_URL'] is None
    assert got['KSTACK_SPLICEDOCK_AGY_URL'] is None
    assert got['KSTACK_HERDR_MCP_JS'] is None


def test_splicedock_url_from_base_strips_trailing_question_mark():
    got = variables({'KSTACK_SPLICEDOCK_URL': EDGE + '?'})
    assert got['KSTACK_SPLICEDOCK_MCP_URL'] == EDGE + '?profile=workspace'


def test_pinned_splicedock_url_wins():
    got = variables({'KSTACK_SPLICEDOCK_URL': EDGE, 'SPLICEDOCK_MCP_URL': 'http://127.0.0.1:9/mcp'})
    assert got['KSTACK_SPLICEDOCK_MCP_URL'] == 'http://127.0.0.1:9/mcp'


def test_agy_url_follows_profile_rule():
    base = {'KSTACK_SPLICEDOCK_URL': EDGE}
    assert variables(base)['KSTACK_SPLICEDOCK_AGY_URL'] == EDGE + '?profile=workspace'
    narrow = variables({**base, 'KSTACK_SPLICEDOCK_PROFILE_AGY': 'review'})
    assert narrow['KSTACK_SPLICEDOCK_AGY_URL'] == EDGE + '?profile=review'


def test_agy_workspace_profile_uses_the_pinned_url():
    got = variables({'KSTACK_SPLICEDOCK_URL': EDGE, 'SPLICEDOCK_MCP_URL': 'http://127.0.0.1:9/mcp'})
    assert got['KSTACK_SPLICEDOCK_AGY_URL'] == 'http://127.0.0.1:9/mcp'


def test_bad_agy_profile_is_rejected():
    with pytest.raises(ProtocolError):
        variables({'KSTACK_SPLICEDOCK_URL': EDGE, 'KSTACK_SPLICEDOCK_PROFILE_AGY': 'a/b'})


def test_herdr_paths_expand_home_and_tilde():
    got = variables({'KSTACK_HERDR_MCP_JS': '$HOME/herdr/mcp.js', 'KSTACK_HERDR_HC': '~/bin/hc',
                     'KSTACK_HERDR_APP': '/opt/herdr-app', 'KSTACK_NODE': '/opt/node/bin/node'})
    assert got['KSTACK_HERDR_MCP_JS'] == str(HOME) + '/herdr/mcp.js'
    assert got['KSTACK_HERDR_HC'] == str(HOME) + '/bin/hc'
    assert got['KSTACK_HERDR_APP'] == '/opt/herdr-app'
    assert got['KSTACK_NODE'] == '/opt/node/bin/node'


@pytest.mark.parametrize('bad', ['a\nb', 'a\x00b', 'a\rb'])
def test_resolved_values_reject_control_characters(bad):
    with pytest.raises(ProtocolError):
        variables({'KSTACK_HERDR_MCP_JS': bad})


# --- equivalence with scripts/claude-home.py ---------------------------------

def load_claude_home(monkeypatch, tmp_path, values):
    for key in ('KSTACK_SPLICEDOCK_URL', 'SPLICEDOCK_MCP_URL', 'KSTACK_SPLICEDOCK_PROFILE_AGY',
                'KSTACK_HERDR_MCP_JS', 'KSTACK_HERDR_HC', 'KSTACK_HERDR_APP', 'KSTACK_NODE'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'cfg'))
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    spec = importlib.util.spec_from_file_location('claude_home_under_test', ROOT / 'scripts' / 'claude-home.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CASES = [
    {'KSTACK_SPLICEDOCK_URL': EDGE},
    {'KSTACK_SPLICEDOCK_URL': EDGE + '?'},
    {'KSTACK_SPLICEDOCK_URL': EDGE, 'SPLICEDOCK_MCP_URL': 'http://127.0.0.1:9/mcp'},
    {'KSTACK_SPLICEDOCK_URL': EDGE, 'KSTACK_SPLICEDOCK_PROFILE_AGY': 'review'},
    {'KSTACK_SPLICEDOCK_URL': EDGE, 'KSTACK_HERDR_MCP_JS': '$HOME/h/mcp.js', 'KSTACK_HERDR_HC': '~/hc',
     'KSTACK_HERDR_APP': '/x/app', 'KSTACK_NODE': '/n/node'},
    {'KSTACK_SPLICEDOCK_URL': EDGE, 'KSTACK_HERDR_MCP_JS': '/h/mcp.js'},
]


@pytest.mark.parametrize('values', CASES)
def test_resolver_matches_claude_home(monkeypatch, tmp_path, values):
    ch = load_claude_home(monkeypatch, tmp_path, values)
    got = mcp_resolve.resolve_vars(lookup_from(values), tmp_path)
    assert got['KSTACK_SPLICEDOCK_MCP_URL'] == ch.splicedock_url()
    assert got['KSTACK_SPLICEDOCK_AGY_URL'] == ch.agy_url()
    herdr = ch.herdr_entry()
    if herdr is None:
        assert got['KSTACK_HERDR_MCP_JS'] is None
        return
    assert got['KSTACK_NODE'] == herdr['command']
    assert got['KSTACK_HERDR_MCP_JS'] == herdr['args'][0]
    assert got['KSTACK_HERDR_HC'] == herdr.get('env', {}).get('HERDR_MCP_HC')
    assert got['KSTACK_HERDR_APP'] == herdr.get('env', {}).get('HERDR_MCP_APP')


# --- item validation ---------------------------------------------------------

def test_valid_item_passes():
    mcp_resolve.validate_item(item({'command': 'graft', 'args': ['mcp'], 'env': {'A': 'b'}, 'n': 3, 'ok': True}))


@pytest.mark.parametrize('name', ['', 'a b', 'a.b', 'a' * 65, '../x', 'a]'])
def test_bad_names_are_rejected(name):
    with pytest.raises(ProtocolError):
        mcp_resolve.validate_item(item({'command': 'x'}, name=name))


@pytest.mark.parametrize('spec', [
    {'x': 1.5}, {'x': None}, {'x': [1]}, {'x': {'a': 1}}, {'x': {'a': {'b': 'c'}}},
    {'x': [['a']]}, 'string', ['list'], {}, {'k${HOME}': 'v'}, {'x': '${NOT_ALLOWED}'},
    {'x': '${home}'}, {'x': {'k${HOME}': 'v'}},
])
def test_bad_specs_are_rejected(spec):
    with pytest.raises(ProtocolError):
        mcp_resolve.validate_item(item(spec))


@pytest.mark.parametrize('extra', [
    {'requires': ['NOT_ALLOWED']}, {'requires': 'HOME'}, {'optional': ['nope.deeper.still.x']},
    {'optional': ['missing']}, {'https_only': ['missing']}, {'https_only': [3]}, {'bogus': 1},
])
def test_bad_item_metadata_is_rejected(extra):
    with pytest.raises(ProtocolError):
        mcp_resolve.validate_item(item({'command': 'x'}, **extra))


def test_missing_item_fields_default_to_empty():
    mcp_resolve.validate_item({'name': 'x', 'spec': {'command': 'x'}})


# --- resolution --------------------------------------------------------------

def test_substitution_inside_strings_lists_and_maps():
    vars_ = variables({'KSTACK_HERDR_MCP_JS': '/h/mcp.js'})
    got = mcp_resolve.resolve_item(
        item({'command': '${KSTACK_NODE}', 'args': ['${KSTACK_HERDR_MCP_JS}', '${HOME}/x'], 'env': {'P': '${HOME}'}}),
        vars_)
    assert got == {'command': 'node', 'args': ['/h/mcp.js', f'{HOME}/x'], 'env': {'P': str(HOME)}}


def test_requires_unset_omits_the_server():
    assert mcp_resolve.resolve_item(
        item({'command': 'node', 'args': ['${KSTACK_HERDR_MCP_JS}']}, requires=['KSTACK_HERDR_MCP_JS']),
        variables()) is None


def test_unset_var_without_requires_or_optional_rejects_the_plan():
    with pytest.raises(ProtocolError):
        mcp_resolve.resolve_item(item({'command': '${KSTACK_HERDR_HC}'}), variables())


def test_optional_paths_drop_when_their_var_is_unset():
    spec = {'command': 'n', 'env': {'HC': '${KSTACK_HERDR_HC}', 'APP': '${KSTACK_HERDR_APP}'}}
    it = item(spec, optional=['env.HC', 'env.APP'])
    assert mcp_resolve.resolve_item(it, variables({'KSTACK_HERDR_HC': '/hc'})) == {'command': 'n', 'env': {'HC': '/hc'}}
    assert mcp_resolve.resolve_item(it, variables()) == {'command': 'n'}


def test_optional_top_level_key_drops_when_unset():
    it = item({'command': 'n', 'cwd': '${KSTACK_HERDR_HC}'}, optional=['cwd'])
    assert mcp_resolve.resolve_item(it, variables()) == {'command': 'n'}


def test_https_only_drops_keys_for_plain_http_urls():
    spec = {'type': 'http', 'url': '${KSTACK_SPLICEDOCK_MCP_URL}', 'required': True, 'bearer_token_env_var': 'T'}
    it = item(spec, requires=['KSTACK_SPLICEDOCK_MCP_URL'], https_only=['required', 'bearer_token_env_var'])
    secure = mcp_resolve.resolve_item(it, variables({'KSTACK_SPLICEDOCK_URL': EDGE}))
    assert secure['required'] is True and secure['bearer_token_env_var'] == 'T'
    plain = mcp_resolve.resolve_item(it, variables({'SPLICEDOCK_MCP_URL': 'http://127.0.0.1:9/mcp'}))
    assert plain == {'type': 'http', 'url': 'http://127.0.0.1:9/mcp'}


def test_bool_and_int_values_survive_resolution():
    got = mcp_resolve.resolve_item(item({'command': 'x', 'n': 30, 'ok': False}), variables())
    assert got['n'] == 30 and got['ok'] is False and type(got['ok']) is bool


def test_literal_file_syntax_is_not_a_placeholder():
    spec = {'headers': {'Authorization': 'Bearer {file:~/.config/splicedock/token}'}}
    assert mcp_resolve.resolve_item(item(spec), variables()) == spec


def test_resolved_item_does_not_mutate_the_input():
    it = item({'command': '${KSTACK_NODE}', 'args': ['a']})
    snapshot = repr(it)
    mcp_resolve.resolve_item(it, variables())
    assert repr(it) == snapshot
