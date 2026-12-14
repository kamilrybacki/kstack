"""Hook adapters for agy, pi and opencode, plus the plan step that applies them.

agy: a lossless merge of the kstack-owned top-level ids in ~/.gemini/config/hooks.json.
pi and opencode: whole generated files, owned by kstack through the marker on their first line.
The rendered text matches what `scripts/hooks-sync.py` writes locally (pinned by a test).
"""
from __future__ import annotations

import hashlib
import json
import shlex

from . import generated, safefs
from .merge import EVENTS, HOOK_HARNESSES, SUPPORTED, object_update, parse_json, render_command
from .protocol import ProtocolError

FEATURES = ('hooks-v2', 'opencode-agents-v1')
MERGE_HARNESSES = (*SUPPORTED, 'agy')
GENERATED = {'pi': generated.render_pi, 'opencode': generated.render_opencode}
EXTRA_HARNESSES = tuple(h for h in HOOK_HARNESSES if h not in SUPPORTED)
MAX_FILE = 8 * 1024 * 1024
# agy event name and whether the handler sits directly under it ("flat") or inside a group.
AGY_EVENTS = {'prompt_submit': ('PreInvocation', 'flat'), 'stop': ('Stop', 'flat'),
              'session_start': ('SessionStart', 'flat'), 'pre_tool_use': ('PreToolUse', 'grouped'),
              'post_tool_use': ('PostToolUse', 'grouped')}
BY_MAPPED = {mapped: name for name, mapped in EVENTS.items()}


def registry_event(name: str) -> str:
    """The registry spelling of an event, given either spelling."""
    return name if name in EVENTS else BY_MAPPED[name]


def hook_command(entry: dict, *, windows: bool) -> str:
    """The shell command a hook runs. No ` || :` suffix on posix: these hosts' runtimes ignore failures themselves."""
    if windows:
        return render_command(entry, windows=True)
    return shlex.join([entry['program'], *entry['args']])


def generated_hooks(entries: list, *, windows: bool) -> list:
    return [{'id': entry['id'], 'event': registry_event(entry['event']),
             'command': hook_command(entry, windows=windows), 'timeoutMs': entry['timeout_sec'] * 1000}
            for entry in entries]


def agy_value(entry: dict, *, windows: bool) -> dict:
    event, shape = AGY_EVENTS[registry_event(entry['event'])]
    handler = {'type': 'command', 'command': hook_command(entry, windows=windows), 'timeout': entry['timeout_sec']}
    if shape == 'flat':
        return {event: [handler]}
    group = {'hooks': [handler]}
    if entry.get('matcher'):
        group['matcher'] = entry['matcher']
    return {event: [group]}


def merge_agy(source: str, entries: list, previous: set, *, windows: bool = False) -> tuple[str, list]:
    """Merge the entries into an agy hooks file; returns (text, ids).

    Owned ids are the previous ones plus the current ones; every other top-level key is copied verbatim.
    A source that is empty (or `{}`) is rendered whole, in the layout the local sync writes.
    """
    wanted = {entry['id']: agy_value(entry, windows=windows) for entry in entries}
    ids = [entry['id'] for entry in entries]
    if not source.strip():
        return json.dumps(wanted, indent=2) + '\n', ids
    root = parse_json(source)
    if not root.pairs:
        return (json.dumps(wanted, indent=2) + '\n' if wanted else source), ids
    changes = {}
    for name in previous - set(wanted):
        if root.get(name) is not None:
            changes[name] = None
    for name, value in wanted.items():
        current = root.get(name)
        if current is None or current.value != value:
            changes[name] = json.dumps(value, separators=(',', ':'))
    if not changes:
        return source, ids
    return source[:root.start] + object_update(root, changes) + source[root.end:], ids


def read_text(path, guard) -> tuple[str | None, int]:
    """Current text and mode of a harness file; (None, 0o644) when it does not exist."""
    guard(path)
    kind = safefs.kind(path)
    if kind == 'missing':
        return None, 0o644
    if kind != 'file':
        raise ProtocolError('harness file is not a regular file' if kind != 'link' else 'symlinked harness settings')
    raw, mode = safefs.read_file(path)
    if len(raw) > MAX_FILE:
        raise ProtocolError('harness file too large')
    try:
        return raw.decode('utf-8'), mode
    except UnicodeDecodeError as exc:
        raise ProtocolError('harness file is not UTF-8') from exc


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def agy_digest(values: dict) -> str:
    """Digest of the owned agy entries only: the rest of the shared file is not ours to compare."""
    return text_digest(json.dumps(values, sort_keys=True, separators=(',', ':')))


def agy_owned_values(text: str | None, ids) -> dict | None:
    """The values of the owned ids in an agy hooks file; None when the file cannot vouch for them."""
    if text is None:
        return None
    try:
        root = parse_json(text)
    except ProtocolError:
        return None
    values = {}
    for name in ids:
        found = root.get(name)
        if found is None:
            return None
        values[name] = found.value
    return values


def plan_agy(cfg, entries, owned, windows, guard):
    """Returns (operations, ids, digest); the digest is None when no owned entry should exist."""
    text, mode = read_text(cfg.paths['agy'], guard)
    after, ids = merge_agy(text or '', entries, owned, windows=windows)
    digest = agy_digest({entry['id']: agy_value(entry, windows=windows) for entry in entries}) if entries else None
    if text is None and not ids:
        return [], ids, None
    if after == text:
        return [], ids, digest
    return [{'action': 'merge', 'path': cfg.paths['agy'], 'content': after.encode(), 'mode': mode}], ids, digest


def plan_generated(cfg, harness, entries, owned, windows, guard):
    """Returns (operations, ids, digest); the digest is None when the harness file is not ours to track."""
    path = cfg.paths[harness]
    text, mode = read_text(path, guard)
    ids = [entry['id'] for entry in entries]
    ours = text is not None and generated.is_generated(text)
    if not entries and not (owned and ours):
        return [], ids, None
    if text is not None and not ours and not cfg.adopt:
        raise ProtocolError(f'refusing to overwrite {path}: it was not written by kstack; '
                            'set KSTACK_APPLY_ADOPT_GENERATED=1 to adopt it (the old file is backed up)')
    after = GENERATED[harness](generated_hooks(entries, windows=windows))
    digest = text_digest(after) if entries else None
    if after == text:
        return [], ids, digest
    return [{'action': 'write', 'path': path, 'content': after.encode(), 'mode': mode}], ids, digest


def drift(cfg, old, guard) -> list:
    """Paths of generated hook files that no longer match what the last apply wrote.

    An owned harness with no recorded digest (a receiver upgraded in place) is drift once: the repair apply
    records it. A file that cannot be read safely is drift too.
    """
    found = []
    recorded = old.get('generated', {})
    for harness in EXTRA_HARNESSES:
        ids = old.get('entries', {}).get(harness, [])
        if not ids:
            continue
        path = cfg.paths[harness]
        expected = recorded.get(harness)
        try:
            text, _mode = read_text(path, guard)
            if expected is None or text is None:
                found.append(str(path))
            elif harness == 'agy':
                values = agy_owned_values(text, ids)
                if values is None or agy_digest(values) != expected:
                    found.append(str(path))
            elif text_digest(text) != expected:
                found.append(str(path))
        except (OSError, ProtocolError):
            found.append(str(path))
    return found


def plan_extra(cfg, desired, old, legacy, windows, guard):
    """Operations for agy, pi and opencode.

    Returns (operations, {harness: ids}, merged, {harness: digest}). A harness is touched only when the
    bundle names it or this receiver owns entries for it already, so a bundle that never mentions pi
    leaves a hand-synced pi file alone. The digests describe what the files hold after the operations.
    """
    operations, inventory, merged, digests = [], {}, [], {}
    for harness in EXTRA_HARNESSES:
        entries = desired['entries'].get(harness)
        owned = set(old['entries'].get(harness, []))
        if entries is None and not owned:
            continue
        entries = entries or []
        if harness == 'agy':
            ops, ids, digest = plan_agy(cfg, entries, owned | set(legacy.get('agy', ())), windows, guard)
        else:
            ops, ids, digest = plan_generated(cfg, harness, entries, owned, windows, guard)
        operations.extend(ops)
        inventory[harness] = ids
        if digest:
            digests[harness] = digest
        if ops and harness == 'agy':
            merged.append(harness)
    return operations, inventory, merged, digests
