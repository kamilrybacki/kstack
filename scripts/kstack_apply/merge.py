"""Lossless JSON hook merging: unmanaged JSON value slices are copied verbatim."""
from __future__ import annotations

import base64
import json
import shlex

from .protocol import ProtocolError

MARKER = 'dotfiles-hooks-registry'
EVENTS = {'prompt_submit': 'UserPromptSubmit', 'stop': 'Stop', 'pre_tool_use': 'PreToolUse',
          'post_tool_use': 'PostToolUse', 'session_start': 'SessionStart'}
# claude and codex merge into a shared settings JSON; agy merges into its hooks file, and pi and
# opencode are whole generated files (see adapters.py). Every harness below takes structured entries.
SUPPORTED = ('claude', 'codex')
HOOK_HARNESSES = (*SUPPORTED, 'agy', 'pi', 'opencode')


def render_command(entry, *, windows=False):
    argv = [entry['program']] + entry['args']
    if windows:
        # cmd.exe quoting cannot safely represent arbitrary shell metacharacters.
        # A PowerShell encoded literal argv script works through cmd.exe as well.
        # PowerShell treats the smart-quote characters as quote characters too, so every
        # one of them (not just ') must be doubled inside a single-quoted literal.
        quotes = "'\u2018\u2019\u201a\u201b"
        literal = lambda text: "'" + ''.join(char * 2 if char in quotes else char for char in text) + "'"
        script = '$global:LASTEXITCODE = $null; & ' + ' '.join(literal(value) for value in argv)
        if entry.get('fail_open'):
            script += '; exit 0'
        else:
            # A program that never launched leaves $LASTEXITCODE null; fail closed on that.
            script += '; if ($null -eq $LASTEXITCODE) { exit 1 } else { exit $LASTEXITCODE }'
        return 'powershell.exe -NoProfile -NonInteractive -EncodedCommand ' + base64.b64encode(script.encode('utf-16le')).decode('ascii')
    command = shlex.join(argv)
    return command + ' || :' if entry.get('fail_open') else command


def validate_entries(entries):
    if not isinstance(entries, dict):
        raise ProtocolError('entries must be a per-harness object')
    for harness, items in entries.items():
        if harness not in HOOK_HARNESSES or not isinstance(items, list):
            raise ProtocolError('invalid harness entries')
        seen = set()
        for entry in items:
            if not isinstance(entry, dict) or set(entry) - {'id', 'event', 'program', 'args', 'timeout_sec', 'fail_open', 'matcher'}:
                raise ProtocolError('invalid structured hook')
            identity = entry.get('id')
            if not isinstance(identity, str) or not identity or identity in seen:
                raise ProtocolError('invalid or duplicate hook id')
            seen.add(identity)
            if entry.get('event') not in EVENTS and entry.get('event') not in EVENTS.values():
                raise ProtocolError('invalid hook event')
            if not isinstance(entry.get('program'), str) or not entry['program'] or '\x00' in entry['program']:
                raise ProtocolError('invalid hook program')
            if not isinstance(entry.get('args'), list) or any(not isinstance(arg, str) or '\x00' in arg for arg in entry['args']):
                raise ProtocolError('invalid hook argv')
            if type(entry.get('timeout_sec')) is not int or not 0 < entry['timeout_sec'] <= 86400:
                raise ProtocolError('invalid hook timeout')
            if type(entry.get('fail_open')) is not bool:
                raise ProtocolError('invalid fail_open')
            if 'matcher' in entry and not isinstance(entry['matcher'], str):
                raise ProtocolError('invalid matcher')


class Node:
    def __init__(self, source, start, end, value, pairs=None, items=None):
        self.source, self.start, self.end, self.value = source, start, end, value
        self.pairs, self.items = pairs, items

    @property
    def raw(self):
        return self.source[self.start:self.end]

    def get(self, key):
        return next((child for name, _, child in self.pairs or [] if name == key), None)


def parse_json(source):
    decoder = json.JSONDecoder()

    def ws(index):
        while index < len(source) and source[index] in ' \t\r\n':
            index += 1
        return index

    def parse(index, depth=0):
        if depth > 100:
            raise ValueError('JSON nesting limit')
        index = ws(index)
        start = index
        if source[index] == '{':
            pairs, value = [], {}
            index = ws(index + 1)
            while source[index] != '}':
                key_start = index
                key, end = decoder.raw_decode(source, index)
                if not isinstance(key, str) or key in value or source[ws(end)] != ':':
                    raise ValueError('invalid or duplicate JSON key')
                child, index = parse(ws(end) + 1, depth + 1)
                pairs.append((key, key_start, child))
                value[key] = child.value
                index = ws(index)
                if source[index] == '}':
                    break
                if source[index] != ',':
                    raise ValueError('invalid object')
                index = ws(index + 1)
                if source[index] == '}':
                    raise ValueError('trailing comma')
            return Node(source, start, index + 1, value, pairs=pairs), index + 1
        if source[index] == '[':
            items = []
            index = ws(index + 1)
            while source[index] != ']':
                child, index = parse(index, depth + 1)
                items.append(child)
                index = ws(index)
                if source[index] == ']':
                    break
                if source[index] != ',':
                    raise ValueError('invalid array')
                index = ws(index + 1)
                if source[index] == ']':
                    raise ValueError('trailing comma')
            return Node(source, start, index + 1, [child.value for child in items], items=items), index + 1
        value, end = decoder.raw_decode(source, index)
        return Node(source, start, end, value), end

    try:
        root, end = parse(0)
        if ws(end) != len(source) or not isinstance(root.value, dict):
            raise ValueError('expected JSON object')
        return root
    except (ValueError, IndexError, RecursionError) as exc:
        raise ProtocolError('invalid harness settings JSON') from exc


def object_update(node, changes):
    if not changes:
        return node.raw
    # Replace values in-place when keys are unchanged; preserve all other bytes.
    existing = {key for key, _, _ in node.pairs}
    if set(changes) <= existing and all(value is not None for value in changes.values()):
        result, offset = '', node.start
        for key, _, child in node.pairs:
            if key in changes:
                result += node.source[offset:child.start] + changes[key]
                offset = child.end
        return result + node.source[offset:node.end]
    parts = []
    for key, start, child in node.pairs:
        if key in changes and changes[key] is None:
            continue
        parts.append(node.source[start:child.start] + changes.get(key, child.raw))
    for key, content in changes.items():
        if key not in existing and content is not None:
            parts.append(json.dumps(key) + ':' + content)
    return '{' + ','.join(parts) + '}'


def merge_settings(source, entries, previous, harness, *, windows=False):
    root = parse_json(source)
    hooks = root.get('hooks')
    if hooks is not None and not isinstance(hooks.value, dict):
        raise ProtocolError('hooks section must be an object')
    if hooks is None:
        hooks = parse_json('{}')
    changes = {}
    removed = []
    for event, _, groups in hooks.pairs:
        if not isinstance(groups.value, list):
            raise ProtocolError('hook event must contain an array')
        kept_groups = []
        changed = False
        for group in groups.items:
            children = group.get('hooks') if isinstance(group.value, dict) else None
            if children is None:
                kept_groups.append(group.raw)
                continue
            if not isinstance(children.value, list):
                raise ProtocolError('hook group must contain an array')
            kept = []
            for hook in children.items:
                value = hook.value
                owned = isinstance(value, dict) and (value.get('_managedBy') == MARKER or value.get('command') in previous)
                if owned:
                    removed.append({'event': event, 'command': value.get('command', '')})
                    changed = True
                else:
                    kept.append(hook.raw)
            if len(kept) == len(children.items):
                kept_groups.append(group.raw)
            elif kept:
                kept_groups.append(object_update(group, {'hooks': '[' + ','.join(kept) + ']'}))
        if changed:
            changes[event] = '[' + ','.join(kept_groups) + ']' if kept_groups else None

    commands = []
    for entry in entries:
        event = EVENTS.get(entry['event'], entry['event'])
        command = render_command(entry, windows=windows)
        commands.append(command)
        hook = {'type': 'command', 'command': command, 'timeout': entry['timeout_sec'] * (1000 if harness == 'codex' else 1)}
        group = {'hooks': [hook]}
        if entry.get('matcher'):
            group['matcher'] = entry['matcher']
        content = changes.get(event)
        if event not in changes:
            old = hooks.get(event)
            content = old.raw if old is not None else None
        encoded = json.dumps(group, separators=(',', ':'))
        changes[event] = (content[:-1] + (',' if content[1:-1].strip() else '') + encoded + ']') if content else '[' + encoded + ']'
    if not changes:
        return source, commands, removed
    merged = object_update(root, {'hooks': object_update(hooks, changes)})
    # Keep root-level leading/trailing whitespace too.
    return source[:root.start] + merged + source[root.end:], commands, removed
