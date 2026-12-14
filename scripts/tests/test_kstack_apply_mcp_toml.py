"""Line-based lossless editing of [mcp_servers.*] tables in a Codex config.toml."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_apply import mcp_toml  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

GRAFT = {'command': 'graft', 'args': ['mcp']}
HTTP = {'url': 'https://mcp.example.invalid/mcp', 'required': True, 'startup_timeout_sec': 30,
        'bearer_token_env_var': 'SPLICEDOCK_MCP_TOKEN'}
STDIO = {'command': 'node', 'args': ['/x/y.js'], 'env': {'HERDR_MCP_HC': '/bin/hc', 'A': 'b "q"'}}

BASE = '''# my codex config
model = "gpt-x"   # keep

[projects."/home/u/code"]
trust_level = "trusted"

[mcp_servers.old]
command = "old"
args = ["a"]

[mcp_servers.old.env]
K = "v"

[tui]
theme = "dark"
'''


def edit(source, upsert=None, remove=()):
    return mcp_toml.edit_servers(source, upsert or {}, set(remove))


def parse(text):
    if tomllib is None:
        pytest.skip('tomllib needs Python 3.11')
    return tomllib.loads(text)


# --- reading -----------------------------------------------------------------

def test_read_servers_lists_names_in_order():
    assert mcp_toml.read_servers(BASE) == ['old']
    assert mcp_toml.read_servers('') == []
    assert mcp_toml.read_servers('[mcp_servers.b]\nx=1\n[mcp_servers.a]\ny=1\n') == ['b', 'a']


def test_subtables_do_not_count_as_extra_servers():
    assert mcp_toml.read_servers('[mcp_servers.a.env]\nX="1"\n[mcp_servers.a]\nc="x"\n') == ['a']


def test_quoted_and_spaced_headers_are_understood():
    assert mcp_toml.read_servers('[mcp_servers."herdr"]\nc="x"\n') == ['herdr']
    assert mcp_toml.read_servers('[ mcp_servers.herdr ]\nc="x"\n') == ['herdr']
    assert mcp_toml.read_servers('[mcp_servers.herdr] # note\nc="x"\n') == ['herdr']
    assert mcp_toml.read_servers("[mcp_servers.'herdr'.env]\nA='b'\n") == ['herdr']


# --- refusals ----------------------------------------------------------------

@pytest.mark.parametrize('bad', [
    'mcp_servers = { a = { command = "x" } }\n',
    'mcp_servers.a.command = "x"\n',
    'mcp_servers.a = { command = "x" }\n',
    '[[mcp_servers]]\ncommand = "x"\n',
    '[[mcp_servers.a]]\ncommand = "x"\n',
    '[mcp_servers]\na = 1\n',
    '[mcp_servers.a]\ncommand = "x"\nx = """\nmulti\n"""\n',
    "[tui]\nx = '''\nm\n'''\n",
    '[mcp_servers.a\ncommand = "x"\n',
    '[mcp_servers.a]\n[mcp_servers.a]\ncommand = "x"\n',
])
def test_unsupported_shapes_are_refused(bad):
    with pytest.raises(ProtocolError):
        mcp_toml.read_servers(bad)
    with pytest.raises(ProtocolError):
        edit(bad, {'new': GRAFT})


def test_a_bare_mcp_servers_header_without_keys_is_tolerated():
    assert mcp_toml.read_servers('[mcp_servers]\n\n[mcp_servers.a]\nc="x"\n') == ['a']


def test_similarly_named_tables_are_not_mcp_servers():
    src = '[mcp_servers_extra.a]\nx=1\n[other.mcp_servers.a]\ny=1\n'
    assert mcp_toml.read_servers(src) == []
    assert edit(src, {'n': GRAFT}).startswith(src)


def test_comment_lines_that_look_like_headers_are_ignored():
    src = '# [mcp_servers.fake]\n[mcp_servers.a]\nc = "x" # [mcp_servers.b]\n'
    assert mcp_toml.read_servers(src) == ['a']


# --- rendering ---------------------------------------------------------------

def test_render_server_emits_scalars_lists_and_env_subtable():
    text = mcp_toml.render_server('herdr', STDIO)
    assert text.startswith('[mcp_servers.herdr]\n')
    assert 'command = "node"\n' in text and 'args = ["/x/y.js"]\n' in text
    assert '[mcp_servers.herdr.env]\n' in text
    assert 'A = "b \\"q\\""\n' in text
    if tomllib:
        assert tomllib.loads(text) == {'mcp_servers': {'herdr': STDIO}}


def test_render_server_handles_bool_and_int_and_escapes():
    text = mcp_toml.render_server('s', HTTP)
    assert 'required = true\n' in text and 'startup_timeout_sec = 30\n' in text
    odd = mcp_toml.render_server('s', {'command': 'a\\b\n\t"c"\x01', 'args': []})
    if tomllib:
        assert tomllib.loads(odd)['mcp_servers']['s']['command'] == 'a\\b\n\t"c"\x01'


@pytest.mark.parametrize('spec', [
    {'command': 1.5}, {'command': None}, {'args': [1]}, {'env': {'a': 1}}, {'x': {'y': {'z': 'w'}}}, {'bad key': 'v'},
])
def test_render_server_refuses_unrepresentable_specs(spec):
    with pytest.raises(ProtocolError):
        mcp_toml.render_server('s', spec)


@pytest.mark.parametrize('name', ['a b', 'a.b', '', 'a"b', 'x]'])
def test_render_server_refuses_bad_names(name):
    with pytest.raises(ProtocolError):
        mcp_toml.render_server(name, GRAFT)


# --- editing -----------------------------------------------------------------

def test_matching_server_is_a_byte_for_byte_noop():
    src = edit('', {'graft': GRAFT})
    assert edit(src, {'graft': GRAFT}) == src


def test_every_byte_outside_owned_tables_is_preserved():
    out = edit(BASE, {'new': GRAFT}, remove={'old'})
    assert out.startswith('# my codex config\nmodel = "gpt-x"   # keep\n\n[projects."/home/u/code"]\ntrust_level = "trusted"\n\n')
    assert out.endswith('[tui]\ntheme = "dark"\n') or '[tui]\ntheme = "dark"\n' in out
    assert '[mcp_servers.old' not in out
    data = parse(out)
    assert data['mcp_servers'] == {'new': GRAFT}
    assert data['tui'] == {'theme': 'dark'} and data['model'] == 'gpt-x'


def test_removal_takes_the_subtables_too_but_not_the_next_table():
    out = edit(BASE, remove={'old'})
    assert 'command = "old"' not in out and 'K = "v"' not in out and '[tui]' in out
    assert out == BASE.replace('[mcp_servers.old]\ncommand = "old"\nargs = ["a"]\n\n[mcp_servers.old.env]\nK = "v"\n\n', '')


def test_replacing_a_server_swaps_the_table_and_its_subtables_in_place():
    out = edit(BASE, {'old': STDIO})
    assert out.index('[projects') < out.index('[mcp_servers.old]') < out.index('[tui]')
    assert out.count('[mcp_servers.old.env]') == 1 and 'K = "v"' not in out
    if tomllib:
        assert tomllib.loads(out)['mcp_servers'] == {'old': STDIO}


def test_new_servers_are_appended_after_the_last_owned_table_or_at_the_end():
    out = edit(BASE, {'zeta': GRAFT})
    assert out.index('[mcp_servers.old.env]') < out.index('[mcp_servers.zeta]') < out.index('[tui]')
    plain = edit('model = "x"\n', {'a': GRAFT})
    assert plain.startswith('model = "x"\n\n[mcp_servers.a]\n')


def test_missing_file_and_zero_byte_file_get_only_the_owned_tables():
    out = edit('', {'a': GRAFT, 'b': HTTP})
    assert out.startswith('[mcp_servers.a]\n') and parse(out)['mcp_servers'] == {'a': GRAFT, 'b': HTTP} if tomllib else True
    assert edit('', remove={'x'}) == ''


def test_unowned_servers_are_untouched():
    src = '[mcp_servers.mine]\ncommand = "m"  # mine\n\n[mcp_servers.mine.env]\nA = "1"\n'
    out = edit(src, {'new': GRAFT})
    assert out.startswith(src)


def test_crlf_files_stay_crlf():
    src = BASE.replace('\n', '\r\n')
    out = edit(src, {'new': STDIO}, remove={'old'})
    assert '\n' not in out.replace('\r\n', '')
    assert out.startswith('# my codex config\r\nmodel = "gpt-x"   # keep\r\n')


def test_file_without_trailing_newline_gets_one_before_appended_tables():
    out = edit('model = "x"', {'a': GRAFT})
    assert out.startswith('model = "x"\n\n[mcp_servers.a]')
    out2 = edit('[tui]\ntheme = "d"', {'a': GRAFT})
    assert out2.startswith('[tui]\ntheme = "d"\n\n[mcp_servers.a]')


def test_bom_is_preserved():
    assert edit('﻿model = "x"\n', {'a': GRAFT}).startswith('﻿model = "x"\n')


def test_trailing_comment_on_header_line_does_not_confuse_removal():
    src = '[mcp_servers.a] # note\ncommand = "a"\n[tui]\nx = 1\n'
    assert edit(src, remove={'a'}) == '[tui]\nx = 1\n'


def test_blank_lines_and_comments_between_owned_tables_follow_the_table_above():
    src = '[mcp_servers.a]\nc = "a"\n\n# about b\n[mcp_servers.b]\nc = "b"\n'
    out = edit(src, remove={'a'})
    assert out == '# about b\n[mcp_servers.b]\nc = "b"\n'


@pytest.mark.skipif(tomllib is None, reason='tomllib needs Python 3.11')
def test_verifier_rejects_output_that_does_not_round_trip(monkeypatch):
    monkeypatch.setattr(mcp_toml, 'render_server', lambda name, spec: '[mcp_servers.%s]\ncommand = "other"\n' % name)
    with pytest.raises(ProtocolError):
        edit('', {'a': GRAFT})


def test_idempotent_across_repeated_applies():
    once = edit(BASE, {'a': GRAFT, 'b': STDIO}, remove={'old'})
    assert edit(once, {'a': GRAFT, 'b': STDIO}, remove={'old'}) == once
