"""Line-based lossless editing of `[mcp_servers.*]` tables in a Codex `config.toml`.

An owned server is its `[mcp_servers.<name>]` table plus every `[mcp_servers.<name>.<sub>]`
table. Every other line is copied verbatim. Shapes that a line editor cannot handle safely
(inline/dotted `mcp_servers`, arrays of tables, multi-line strings anywhere) refuse the plan.
When `tomllib` exists (Python 3.11+) the result is parsed and checked to round-trip.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, NamedTuple

from .mcp_resolve import NAME_RE
from .protocol import ProtocolError

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - exercised on 3.10 only
    tomllib = None

TABLE = 'mcp_servers'
_BARE = re.compile(r'[A-Za-z0-9_-]+')
_ROOT_KEY = re.compile(r'''^\s*(?:mcp_servers|"mcp_servers"|'mcp_servers')\s*[.=]''')
_BOM = '﻿'


class _Section(NamedTuple):
    path: tuple[str, ...] | None  # None = the root table before the first header
    start: int
    end: int  # exclusive line index; excludes comments attached to the next header


def _lines(text: str) -> list[str]:
    return re.findall(r'[^\n]*\n|[^\n]+', text)


def _skip_ws(text: str, index: int) -> int:
    while index < len(text) and text[index] in ' \t':
        index += 1
    return index


def _key_component(text: str, index: int) -> tuple[str, int]:
    if index < len(text) and text[index] == '"':
        match = re.compile(r'"((?:[^"\\\n]|\\.)*)"').match(text, index)
        if not match:
            raise ProtocolError('invalid TOML key')
        return match.group(1).replace('\\"', '"').replace('\\\\', '\\'), match.end()
    if index < len(text) and text[index] == "'":
        end = text.find("'", index + 1)
        if end < 0:
            raise ProtocolError('invalid TOML key')
        return text[index + 1:end], end + 1
    match = _BARE.match(text, index)
    if not match:
        raise ProtocolError('invalid TOML key')
    return match.group(0), match.end()


def _parse_header(stripped: str) -> tuple[tuple[str, ...], bool]:
    array = stripped.startswith('[[')
    index, path = 2 if array else 1, []
    while True:
        index = _skip_ws(stripped, index)
        name, index = _key_component(stripped, index)
        path.append(name)
        index = _skip_ws(stripped, index)
        if index < len(stripped) and stripped[index] == '.':
            index += 1
            continue
        closer = ']]' if array else ']'
        if not stripped.startswith(closer, index):
            raise ProtocolError('invalid TOML table header')
        rest = stripped[index + len(closer):].strip()
        if rest and not rest.startswith('#'):
            raise ProtocolError('invalid TOML table header')
        return tuple(path), array


def _bracket_delta(line: str) -> int:
    depth, quote, index = 0, '', 0
    while index < len(line):
        char = line[index]
        if quote:
            if char == '\\' and quote == '"':
                index += 1
            elif char == quote:
                quote = ''
        elif char in '"\'':
            quote = char
        elif char == '#':
            break
        elif char in '[{':
            depth += 1
        elif char in ']}':
            depth -= 1
        index += 1
    return depth


def _scan(text: str) -> list[_Section]:
    if '"""' in text or "'''" in text:
        raise ProtocolError('config.toml contains a multi-line string; refusing to edit MCP servers')
    lines = _lines(text)
    headers: list[tuple[int, tuple[str, ...]]] = []
    depth, current = 0, None
    seen: set[tuple[str, ...]] = set()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if depth == 0 and stripped.startswith('['):
            path, array = _parse_header(stripped)
            if path[0] == TABLE and (array or path in seen):
                raise ProtocolError('unsupported or duplicate [mcp_servers] table in config.toml')
            seen.add(path)
            headers.append((index, path))
            current = path
            continue
        if depth == 0 and stripped and not stripped.startswith('#'):
            if current is None and _ROOT_KEY.match(line):
                raise ProtocolError('mcp_servers defined as an inline or dotted key; refusing to edit')
            if current == (TABLE,):
                raise ProtocolError('keys directly under [mcp_servers]; refusing to edit')
        if not stripped.startswith('#'):
            depth = max(0, depth + _bracket_delta(line))
    starts = [(0, None)] + headers
    sections = []
    for number, (start, path) in enumerate(starts):
        end = starts[number + 1][0] if number + 1 < len(starts) else len(lines)
        if number + 1 < len(starts):
            while end - 1 > start and lines[end - 1].strip().startswith('#'):
                end -= 1
        if end > start:
            sections.append(_Section(path, start, end))
    return sections


def _owned(sections: list[_Section]) -> dict[str, list[_Section]]:
    owned: dict[str, list[_Section]] = {}
    for section in sections:
        if section.path and section.path[0] == TABLE and len(section.path) >= 2:
            owned.setdefault(section.path[1], []).append(section)
    return owned


def _split_bom(source: str) -> tuple[str, str]:
    return (_BOM, source[1:]) if source.startswith(_BOM) else ('', source)


def read_servers(source: str) -> list[str]:
    """Names of the `[mcp_servers.<name>]` servers present, in file order."""
    return list(_owned(_scan(_split_bom(source)[1])))


# --- rendering ---------------------------------------------------------------

_ESCAPES = {'\\': '\\\\', '"': '\\"', '\b': '\\b', '\t': '\\t', '\n': '\\n', '\f': '\\f', '\r': '\\r'}


def _string(value: str) -> str:
    out = ''.join(_ESCAPES.get(c, f'\\u{ord(c):04x}' if ord(c) < 0x20 or ord(c) == 0x7F else c) for c in value)
    return f'"{out}"'


def _key(name: str) -> str:
    return name if _BARE.fullmatch(name) else _string(name)


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return '[' + ', '.join(_string(item) for item in value) + ']'
    raise ProtocolError('MCP spec value cannot be written as TOML')


def render_server(name: str, spec: Mapping[str, Any]) -> str:
    """Render one server as `[mcp_servers.<name>]` plus subtables, LF-terminated."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ProtocolError('invalid MCP server name')
    head, subtables = [f'[{TABLE}.{name}]'], []
    for key, value in spec.items():
        if not isinstance(key, str) or not _BARE.fullmatch(key):
            raise ProtocolError('MCP spec key cannot be written as a bare TOML key')
        if isinstance(value, dict):
            if any(not isinstance(k, str) or not isinstance(v, str) for k, v in value.items()):
                raise ProtocolError('MCP spec maps must contain only strings')
            subtables.append(f'[{TABLE}.{name}.{key}]')
            subtables.extend(f'{_key(k)} = {_string(v)}' for k, v in value.items())
        else:
            head.append(f'{key} = {_scalar(value)}')
    return '\n'.join(head + subtables) + '\n'


# --- editing -----------------------------------------------------------------

def _owned_text(lines: list[str], sections: list[_Section]) -> str:
    parts = []
    for section in sections:
        chunk = lines[section.start:section.end]
        while chunk and not chunk[-1].strip():
            chunk = chunk[:-1]
        parts.append(''.join(chunk).replace('\r\n', '\n'))
    return ''.join(parts)


def server_matches(source: str, name: str, spec: Mapping[str, Any]) -> bool:
    """True when the file already holds exactly the rendering of `spec` for `name`."""
    text = _split_bom(source)[1]
    sections = _owned(_scan(text)).get(name)
    return bool(sections) and _owned_text(_lines(text), sections) == render_server(name, spec)


def _trailing_blanks(lines: list[str], section: _Section) -> int:
    count = 0
    while section.end - count - 1 > section.start and not lines[section.end - count - 1].strip():
        count += 1
    return count


def _replace_lines(lines: list[str], edits: list[tuple[int, int, str]]) -> list[str]:
    out, cursor = [], 0
    for start, end, replacement in sorted(edits, key=lambda edit: edit[0]):
        out.extend(lines[cursor:start])
        if replacement:
            out.append(replacement)
        cursor = end
    return out + lines[cursor:]


def _append(text: str, rendered: list[str], newline: str) -> str:
    sections = _scan(text)
    last = [s for s in sections if s.path and s.path[0] == TABLE and len(s.path) >= 2]
    lines = _lines(text)
    cut = last[-1].end if last else len(lines)
    pre, rest = ''.join(lines[:cut]), ''.join(lines[cut:])
    if pre and not pre.endswith('\n'):
        pre += newline
    if pre.strip() and _lines(pre)[-1].strip():
        pre += newline
    block = newline.join(item.replace('\n', newline) for item in rendered)
    return pre + block + (newline if rest else '') + rest


def _verify(original: str, result: str, upsert: Mapping[str, Any], remove: set[str]) -> None:
    if tomllib is None:
        return
    try:
        before, after = tomllib.loads(original), tomllib.loads(result)
    except tomllib.TOMLDecodeError as exc:
        raise ProtocolError('config.toml is not valid TOML after the MCP edit') from exc
    owned = set(upsert) | remove
    servers_before, servers_after = before.pop(TABLE, {}), after.pop(TABLE, {})
    if not isinstance(servers_before, dict) or not isinstance(servers_after, dict):
        raise ProtocolError('mcp_servers must be a table')
    if before != after:
        raise ProtocolError('MCP edit changed unrelated config.toml content')
    if {k: v for k, v in servers_before.items() if k not in owned} != {k: v for k, v in servers_after.items() if k not in owned}:
        raise ProtocolError('MCP edit changed an unowned server')
    if any(name in servers_after for name in remove - set(upsert)):
        raise ProtocolError('MCP edit did not remove a server')
    for name, spec in upsert.items():
        if servers_after.get(name) != dict(spec):
            raise ProtocolError('MCP edit did not round-trip for server ' + name)


def server_blocks(source: str) -> dict[str, str]:
    """The raw text (LF-terminated) of every `[mcp_servers.<name>]` server, for restoring a prior state."""
    text = _split_bom(source)[1]
    lines = _lines(text)
    return {name: _owned_text(lines, found) for name, found in _owned(_scan(text)).items()}


def _edit(source: str, rendered: Mapping[str, str], remove: set[str], check: Any) -> str:
    bom, text = _split_bom(source)
    newline = '\r\n' if '\r\n' in text else '\n'
    owned, lines = _owned(_scan(text)), _lines(text)
    edits: list[tuple[int, int, str]] = []
    adds: list[str] = []
    for name in sorted(remove):
        if name in owned and name not in rendered:
            edits.extend((s.start, s.end, '') for s in owned[name])
    for name, block in rendered.items():
        found = owned.get(name)
        if not found:
            adds.append(block)
        elif _owned_text(lines, found) != block:
            first = found[0]
            keep = newline * _trailing_blanks(lines, first)
            edits.append((first.start, first.end, block.replace('\n', newline) + keep))
            edits.extend((s.start, s.end, '') for s in found[1:])
    result = ''.join(_replace_lines(lines, edits))
    if adds:
        result = _append(result, adds, newline)
    if result == text:
        return source
    check(text, result)
    return bom + result


def edit_servers(source: str, upsert: Mapping[str, Mapping[str, Any]], remove: set[str] | frozenset[str]) -> str:
    """Return `source` with the owned servers upserted/removed; every other line preserved."""
    rendered = {name: render_server(name, spec) for name, spec in upsert.items()}
    return _edit(source, rendered, set(remove), lambda before, after: _verify(before, after, upsert, set(remove)))


def restore_servers(source: str, blocks: Mapping[str, str], remove: set[str] | frozenset[str]) -> str:
    """Put raw prior server blocks back (and drop `remove`), without interpreting their contents."""
    for name, block in blocks.items():
        if not NAME_RE.fullmatch(name) or not block.startswith(f'[{TABLE}.'):
            raise ProtocolError('invalid MCP server block')
    return _edit(source, blocks, set(remove), lambda before, after: None)
