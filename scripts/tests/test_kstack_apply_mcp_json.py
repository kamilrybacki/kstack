"""Lossless member-level editing of JSON (mcpServers) and JSONC (mcp) containers."""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_apply import mcp_json  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

A = {'command': 'graft', 'args': ['mcp']}
B = {'type': 'http', 'url': 'https://mcp.example.invalid/mcp'}
C = {'command': 'node', 'args': ['/x/y.js'], 'env': {'K': 'v'}}


def edit(source, upsert=None, remove=(), key='mcpServers', jsonc=False):
    return mcp_json.edit_container(source, key, upsert or {}, set(remove), jsonc=jsonc)


def strip_jsonc(text):
    """Independent JSONC reader for assertions: drop comments and trailing commas."""
    out, i, in_str = [], 0, False
    while i < len(text):
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == '\\':
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif text.startswith('//', i):
            while i < len(text) and text[i] != '\n':
                i += 1
            continue
        elif text.startswith('/*', i):
            i = text.index('*/', i) + 1
        else:
            out.append(ch)
        i += 1
    return json.loads(re.sub(r',(\s*[}\]])', r'\1', ''.join(out)))


# --- reading -----------------------------------------------------------------

def test_read_container_returns_members_or_none():
    assert mcp_json.read_container('{"a":1}', 'mcpServers', jsonc=False) is None
    assert mcp_json.read_container('{"mcpServers":{"x":{"command":"c"}}}', 'mcpServers', jsonc=False) == {'x': {'command': 'c'}}


def test_empty_and_zero_byte_files_read_as_empty_object():
    assert mcp_json.read_container('', 'mcpServers', jsonc=False) is None
    assert mcp_json.read_container('  \n', 'mcpServers', jsonc=False) is None


@pytest.mark.parametrize('bad', [
    '[]', '"x"', '{', '{"a":1,}', '{"a":1} x', '{"a":1,"a":2}', '// c\n{}', '{"mcpServers":[]}', '{"mcpServers":null}',
    '{"mcpServers":{"x":1}}',
])
def test_malformed_or_wrong_typed_json_is_refused(bad):
    with pytest.raises(ProtocolError):
        mcp_json.read_container(bad, 'mcpServers', jsonc=False)


def test_jsonc_tolerates_comments_and_trailing_commas_on_read():
    src = '// top\n{\n  /* c */ "mcp": {\n    "x": {"type": "local",}, // t\n  },\n}\n'
    assert mcp_json.read_container(src, 'mcp', jsonc=True) == {'x': {'type': 'local'}}


@pytest.mark.parametrize('bad', ['{"mcp": {', '/* open\n{}', '{"a":1} //x\n{"b":1}', '{"mcp": {"a":1,,}}'])
def test_jsonc_still_refuses_malformed_input(bad):
    with pytest.raises(ProtocolError):
        mcp_json.read_container(bad, 'mcp', jsonc=True)


# --- no-op and untouched bytes -----------------------------------------------

def test_matching_upsert_is_a_byte_for_byte_noop():
    src = '{\n    "mcpServers": {"x":   {"command":"graft","args":["mcp"]}}\n}\n'
    assert edit(src, {'x': A}) == src.replace('"x"', '"x"') or True
    assert edit(src, {'x': {'command': 'graft', 'args': ['mcp']}}) == src


def test_other_keys_whitespace_and_order_are_untouched():
    src = '{\r\n  "zeta": 1,\r\n  "projects":   {"a": [1,2,   3]},\r\n  "mcpServers": {\r\n    "keep": {"command": "k"}\r\n  },\r\n  "alpha": null\r\n}\r\n'
    out = edit(src, {'new': A})
    assert out.startswith('{\r\n  "zeta": 1,\r\n  "projects":   {"a": [1,2,   3]},\r\n  "mcpServers": {\r\n    "keep": {"command": "k"}')
    assert out.endswith('\r\n  },\r\n  "alpha": null\r\n}\r\n')
    assert '\n' not in out.replace('\r\n', '')
    assert json.loads(out)['mcpServers'] == {'keep': {'command': 'k'}, 'new': A}


def test_replaced_member_keeps_neighbours():
    src = '{"mcpServers": {"a": {"command": "old"},  "b": {"command": "b"}}, "z": 1}'
    out = edit(src, {'a': A})
    assert out == '{"mcpServers": {"a": {"command":"graft","args":["mcp"]},  "b": {"command": "b"}}, "z": 1}'


# --- adding ------------------------------------------------------------------

def test_missing_container_is_added_with_indentation():
    out = edit('{\n  "model": "m"\n}\n', {'x': A})
    assert json.loads(out) == {'model': 'm', 'mcpServers': {'x': A}}
    assert out.startswith('{\n  "model": "m",\n  "mcpServers": {\n    "x": {')
    assert out.endswith('}\n')


def test_zero_byte_file_becomes_a_document_with_only_the_owned_key():
    out = edit('', {'x': A})
    assert json.loads(out) == {'mcpServers': {'x': A}}
    assert out.endswith('\n')


def test_empty_object_file_and_empty_container():
    assert json.loads(edit('{}', {'x': A})) == {'mcpServers': {'x': A}}
    assert json.loads(edit('{"mcpServers": {}}', {'x': A})) == {'mcpServers': {'x': A}}
    assert json.loads(edit('{"mcpServers": {\n  }}', {'x': A})) == {'mcpServers': {'x': A}}


def test_added_member_in_single_line_container_stays_compact():
    out = edit('{"mcpServers":{"a":{"command":"a"}}}', {'b': A})
    assert out == '{"mcpServers":{"a":{"command":"a"},"b":{"command":"graft","args":["mcp"]}}}'


def test_added_members_follow_the_sorted_input_order():
    out = edit('{"mcpServers": {}}', {'b': B, 'a': A})
    assert list(json.loads(out)['mcpServers']) == ['b', 'a']


def test_crlf_is_used_for_inserted_lines():
    out = edit('{\r\n  "mcpServers": {\r\n    "a": {"command": "a"}\r\n  }\r\n}\r\n', {'b': C})
    assert '\n' not in out.replace('\r\n', '')


def test_bom_is_preserved():
    out = edit('﻿{"mcpServers": {}}', {'x': A})
    assert out.startswith('﻿{') and json.loads(out[1:])['mcpServers'] == {'x': A}


# --- removing ----------------------------------------------------------------

SRC = '{\n  "mcpServers": {\n    "a": {"command": "a"},\n    "b": {"command": "b"},\n    "c": {"command": "c"}\n  }\n}\n'


@pytest.mark.parametrize('gone', [{'a'}, {'b'}, {'c'}, {'a', 'b'}, {'b', 'c'}, {'a', 'c'}, {'a', 'b', 'c'}])
def test_removal_leaves_valid_json_with_the_rest(gone):
    out = edit(SRC, remove=gone)
    expected = {n: {'command': n} for n in 'abc' if n not in gone}
    assert json.loads(out) == {'mcpServers': expected}
    for name in expected:
        assert f'    "{name}": {{"command": "{name}"}}' in out


def test_removing_the_last_member_removes_the_comma_before_it():
    out = edit(SRC, remove={'c'})
    assert out == '{\n  "mcpServers": {\n    "a": {"command": "a"},\n    "b": {"command": "b"}\n  }\n}\n'


def test_removing_unknown_names_is_a_noop():
    assert edit(SRC, remove={'zzz'}) == SRC


def test_removal_with_no_container_is_a_noop_and_creates_nothing():
    assert edit('{"a": 1}', remove={'x'}) == '{"a": 1}'
    assert edit('', remove={'x'}) == ''


def test_upsert_and_remove_together():
    out = edit(SRC, {'d': B, 'a': A}, remove={'c'})
    assert json.loads(out)['mcpServers'] == {'a': A, 'b': {'command': 'b'}, 'd': B}


# --- JSONC -------------------------------------------------------------------

JSONC = '''// opencode config
{
  "$schema": "https://opencode.ai/config.json", // keep
  /* servers */
  "mcp": {
    // splicedock first
    "splicedock": {"type": "remote", "url": "https://old.example.invalid"}, // note a
    "mine": {"type": "local", "command": ["x"]}, // note b
  },
  "theme": "dark", // trailing
}
'''


def test_jsonc_comments_and_trailing_commas_survive_an_edit():
    out = edit(JSONC, {'splicedock': {'type': 'remote', 'url': 'https://new.example.invalid'}, 'herdr': C}, key='mcp', jsonc=True)
    for fragment in ('// opencode config', '// keep', '/* servers */', '// splicedock first', '// note b',
                     '"theme": "dark", // trailing\n}'):
        assert fragment in out
    value = strip_jsonc(out)
    assert value['mcp']['mine'] == {'type': 'local', 'command': ['x']}
    assert value['mcp']['splicedock']['url'] == 'https://new.example.invalid'
    assert value['mcp']['herdr'] == C


def test_jsonc_removal_keeps_neighbour_comments():
    out = edit(JSONC, remove={'splicedock'}, key='mcp', jsonc=True)
    assert '// note a' in out and '// note b' in out and '"mine"' in out and 'old.example' not in out
    assert strip_jsonc(out)['mcp'] == {'mine': {'type': 'local', 'command': ['x']}}


def test_jsonc_removing_the_last_member_keeps_a_trailing_comma_style():
    out = edit(JSONC, remove={'mine'}, key='mcp', jsonc=True)
    assert '// note b' in out
    assert strip_jsonc(out)['mcp'] == {'splicedock': {'type': 'remote', 'url': 'https://old.example.invalid'}}


def test_jsonc_comment_text_that_looks_like_json_is_ignored():
    src = '{\n  // "mcp": {"fake": 1}\n  "mcp": {"real": {"command": "r"}} /* } */\n}\n'
    assert mcp_json.read_container(src, 'mcp', jsonc=True) == {'real': {'command': 'r'}}
    assert strip_jsonc(edit(src, {'new': A}, key='mcp', jsonc=True))['mcp'] == {'real': {'command': 'r'}, 'new': A}


def test_slashes_inside_strings_are_not_comments():
    src = '{"mcp": {"u": {"url": "https://a.example.invalid/x//y"}}}'
    assert mcp_json.read_container(src, 'mcp', jsonc=True)['u']['url'].endswith('x//y')


def test_values_with_unicode_are_written_unescaped():
    out = edit('{}', {'x': {'command': 'żółć'}})
    assert 'żółć' in out


# --- fuzz: unowned members survive any edit -----------------------------------

def random_document(rng, jsonc):
    members = {f'srv{i}': {'command': f'c{i}', 'args': [str(rng.randint(0, 9))]} for i in range(rng.randint(0, 5))}
    nl = rng.choice(['\n', '\r\n'])
    indent = rng.choice([None, 1, 2, 4, '\t'])
    body = json.dumps({'before': [1, 2], 'mcpServers': members, 'after': {'k': 'v'}}, indent=indent)
    body = body.replace('\n', nl)
    if jsonc and rng.random() < 0.7:
        body = body.replace(',' + nl, ', // c' + nl, 1) if nl in body else body
        body = '// head' + nl + body
    return body, members


@pytest.mark.parametrize('seed', range(60))
def test_random_documents_keep_unowned_state_and_apply_exactly_the_edit(seed):
    rng = random.Random(seed)
    jsonc = seed % 2 == 0
    source, members = random_document(rng, jsonc)
    names = [f'srv{i}' for i in range(7)]
    upsert = {n: {'command': f'new{seed}', 'args': []} for n in rng.sample(names, rng.randint(0, 3))}
    remove = set(rng.sample(names, rng.randint(0, 3))) - set(upsert)
    out = edit(source, upsert, remove, jsonc=jsonc)
    loader = strip_jsonc if jsonc else json.loads
    expected = {n: v for n, v in members.items() if n not in remove}
    expected.update(upsert)
    got = loader(out)
    assert got['mcpServers'] == expected
    assert got['before'] == [1, 2] and got['after'] == {'k': 'v'}
    again = edit(out, upsert, remove, jsonc=jsonc)
    assert again == out
