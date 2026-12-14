"""Lossless member-level editing of a JSON / JSONC object that holds MCP servers.

Only the members of the owned container (`mcpServers` / `mcp`) are touched; every other byte
(key order, whitespace, comments, CRLF, BOM) is copied verbatim. JSONC input is parsed by
masking comments and trailing commas with same-length blanks, so positions found in the masked
text index the original text directly.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, NamedTuple

from .merge import Node, parse_json
from .protocol import ProtocolError

_WS = ' \t\r\n'
_BOM = '﻿'
_UNIT = '  '


class _Parsed(NamedTuple):
    text: str
    blank: str  # comments masked
    masked: str  # comments and trailing commas masked
    blocks: tuple[tuple[int, int], ...]
    root: Node
    container: Node | None
    container_key_start: int


def _mask(source: str, jsonc: bool) -> tuple[str, str, tuple[tuple[int, int], ...]]:
    if not jsonc:
        return source, source, ()
    out, blocks, i, size, in_string = list(source), [], 0, len(source), False
    while i < size:
        char = source[i]
        if in_string:
            i += 2 if char == '\\' else 1
            in_string = in_string and not (char == '"')
            continue
        if char == '"':
            in_string = True
        elif source.startswith('//', i):
            while i < size and source[i] not in '\r\n':
                out[i] = ' '
                i += 1
            continue
        elif source.startswith('/*', i):
            end = source.find('*/', i + 2)
            if end < 0:
                raise ProtocolError('unterminated comment in JSONC')
            for j in range(i, end + 2):
                if source[j] not in '\r\n':
                    out[j] = ' '
            blocks.append((i, end + 2))
            i = end + 2
            continue
        i += 1
    blank = ''.join(out)
    masked, in_string, i = list(blank), False, 0
    while i < size:
        char = blank[i]
        if in_string:
            i += 2 if char == '\\' else 1
            in_string = in_string and not (char == '"')
            continue
        if char == '"':
            in_string = True
        elif char == ',':
            j = i + 1
            while j < size and blank[j] in _WS:
                j += 1
            if j < size and blank[j] in '}]':
                masked[i] = ' '
        i += 1
    return blank, ''.join(masked), tuple(blocks)


def _parse(text: str, key: str, jsonc: bool) -> _Parsed:
    blank, masked, blocks = _mask(text, jsonc)
    root = parse_json(masked)
    container, key_start = root.get(key), -1
    if container is not None:
        key_start = next(start for name, start, _ in root.pairs if name == key)
        if not isinstance(container.value, dict):
            raise ProtocolError(f'{key} must be an object')
        for name, _, member in container.pairs:
            if not isinstance(member.value, dict):
                raise ProtocolError(f'{key}.{name} must be an object')
    return _Parsed(text, blank, masked, blocks, root, container, key_start)


def _split_bom(source: str) -> tuple[str, str]:
    return (_BOM, source[1:]) if source.startswith(_BOM) else ('', source)


def read_container(source: str, key: str, *, jsonc: bool) -> dict[str, Any] | None:
    """Return the owned container's members, or None if absent. Raises on malformed input."""
    _, text = _split_bom(source)
    if not text.strip():
        return None
    parsed = _parse(text, key, jsonc)
    return None if parsed.container is None else dict(parsed.container.value)


def _compact(value: Any) -> str:
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False)


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _splice(text: str, start: int, end: int, replacement: str) -> str:
    return text[:start] + replacement + text[end:]


def _comma_after(parsed: _Parsed, index: int) -> int | None:
    while index < len(parsed.blank) and parsed.blank[index] in _WS:
        index += 1
    return index if index < len(parsed.blank) and parsed.blank[index] == ',' else None


def _line_indent(text: str, position: int) -> str | None:
    prefix = text[text.rfind('\n', 0, position) + 1:position]
    return prefix if not prefix.strip() else None


def _eol(text: str, position: int) -> int:
    end = text.find('\n', position)
    return len(text) if end < 0 else end


def _remove_member(parsed: _Parsed, name: str) -> str:
    text, pairs = parsed.text, parsed.container.pairs
    index = next(i for i, (member, _, _) in enumerate(pairs) if member == name)
    _, key_start, child = pairs[index]
    comma = _comma_after(parsed, child.end)
    if index < len(pairs) - 1:
        following = pairs[index + 1][1]
        if not text[comma + 1:following].strip():
            return _splice(text, key_start, following, '')
        return _splice(text, key_start, comma + 1, '')
    span_end = child.end if comma is None else comma + 1
    previous_comma = _comma_after(parsed, pairs[index - 1][2].end) if index and comma is None else None
    line_start = text.rfind('\n', 0, key_start) + 1
    eol = _eol(text, span_end)
    start, end = key_start, span_end
    if not text[line_start:key_start].strip() and not text[span_end:eol].strip():
        start, end = line_start, min(eol + 1, len(text))
    result = _splice(text, start, end, '')
    return _splice(result, previous_comma, previous_comma + 1, '') if previous_comma is not None else result


def _members_text(entries: list[tuple[str, str]], multiline: bool) -> list[str]:
    separator = ': ' if multiline else ':'
    return [json.dumps(name, ensure_ascii=False) + separator + value for name, value in entries]


def _append(parsed: _Parsed, obj: Node, entries: list[tuple[str, str]], *, multiline: bool,
            indent: str, base: str, newline: str) -> str:
    text, members = parsed.text, _members_text(entries, multiline)
    if obj.pairs:
        last = obj.pairs[-1][2]
        comma = _comma_after(parsed, last.end)
        if not multiline:
            if comma is None:
                return _splice(text, last.end, last.end, ',' + ','.join(members))
            return _splice(text, comma + 1, comma + 1, ','.join(members))
        anchor = last.end if comma is None else comma + 1
        eol = _eol(text, anchor)
        in_block = any(start < eol < end for start, end in parsed.blocks)
        joined = (',' + newline + indent).join(members)
        if eol < len(text) and not parsed.blank[anchor:eol].strip() and not in_block:
            block = indent + joined + ('' if comma is None else ',') + newline
            result = _splice(text, eol + 1, eol + 1, block)
            return result if comma is not None else _splice(result, last.end, last.end, ',')
        if comma is None:
            return _splice(text, last.end, last.end, ',' + newline + indent + joined)
        return _splice(text, anchor, anchor, newline + indent + joined)
    interior_start, interior_end = obj.start + 1, obj.end - 1
    blank_interior = not text[interior_start:interior_end].strip()
    if multiline:
        joined = (',' + newline + indent).join(members)
        if blank_interior:
            return _splice(text, interior_start, interior_end, newline + indent + joined + newline + base)
        return _splice(text, interior_start, interior_start, newline + indent + joined)
    joined = ','.join(members)
    return _splice(text, interior_start, interior_end if blank_interior else interior_start, joined)


def _fresh(key: str, upsert: Mapping[str, Any]) -> str:
    inner = (',\n    ').join(json.dumps(n, ensure_ascii=False) + ': ' + _compact(s) for n, s in upsert.items())
    return '{\n  ' + json.dumps(key) + ': {\n    ' + inner + '\n  }\n}\n'


def _add(parsed: _Parsed, key: str, adds: list[tuple[str, Any]]) -> str:
    text = parsed.text
    newline = '\r\n' if '\r\n' in text else '\n'
    entries = [(name, _compact(spec)) for name, spec in adds]
    if parsed.container is not None:
        base = _line_indent(text, parsed.container_key_start)
        interior = text[parsed.container.start + 1:parsed.container.end - 1]
        if parsed.container.pairs:
            own_line = _line_indent(text, parsed.container.pairs[-1][1])
            multiline, indent = own_line is not None, own_line or ''
        else:
            multiline = '\n' in interior or base is not None
            indent = (base or '') + (base or _UNIT)
        return _append(parsed, parsed.container, entries, multiline=multiline, indent=indent,
                       base=base or '', newline=newline)
    root = parsed.root
    own_line = _line_indent(text, root.pairs[-1][1]) if root.pairs else _UNIT
    multiline, indent = own_line is not None, own_line or ''
    unit = indent or _UNIT
    if multiline:
        body = (',' + newline + indent + unit).join(_members_text(entries, True))
        value = '{' + newline + indent + unit + body + newline + indent + '}'
    else:
        value = '{' + ','.join(_members_text(entries, False)) + '}'
    return _append(parsed, root, [(key, value)], multiline=multiline, indent=indent, base='', newline=newline)


def edit_container(source: str, key: str, upsert: Mapping[str, Any], remove: set[str] | frozenset[str],
                   *, jsonc: bool) -> str:
    """Return `source` with the owned members upserted/removed and every other byte preserved."""
    bom, text = _split_bom(source)
    if not text.strip():
        return bom + _fresh(key, upsert) if upsert else source
    parsed = _parse(text, key, jsonc)
    for name, spec in upsert.items():
        member = None if parsed.container is None else parsed.container.get(name)
        if member is not None and _canon(member.value) != _canon(spec):
            parsed = _parse(_splice(parsed.text, member.start, member.end, _compact(spec)), key, jsonc)
    for name in sorted(remove):
        if parsed.container is not None and parsed.container.get(name) is not None and name not in upsert:
            parsed = _parse(_remove_member(parsed, name), key, jsonc)
    adds = [(name, spec) for name, spec in upsert.items()
            if parsed.container is None or parsed.container.get(name) is None]
    if adds:
        parsed = _parse(_add(parsed, key, adds), key, jsonc)
    return bom + parsed.text
