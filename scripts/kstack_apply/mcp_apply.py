"""Planning, writing, restoring and drift-checking the hub-owned MCP servers of the four harness configs.

The four config paths are fixed here, never taken from a bundle. Only the servers a signed bundle names
(and the inventory remembers) are touched: every other byte of these shared, live files is preserved.
`~/.claude.json` has a concurrent writer (the harness itself), so a write re-reads the file right before
the rename and re-merges once if it moved; rollback re-merges the owned names instead of restoring bytes.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from . import mcp_json, mcp_resolve, mcp_toml, safefs, storage
from .mcp_resolve import NAME_RE
from .protocol import ProtocolError

FORMATS = {'claude': ('json', 'mcpServers'), 'agy': ('json', 'mcpServers'),
           'opencode': ('jsonc', 'mcp'), 'codex': ('toml', 'mcp_servers')}
HARNESSES = tuple(FORMATS)
FILE_LIMIT = 16 * 1024 * 1024
DEFAULT_MODE = 0o600
ACTION = 'mcp_merge'


def mcp_paths(home: Path, config_home: Path) -> dict[str, Path]:
    return {'claude': home / '.claude.json', 'codex': home / '.codex/config.toml',
            'agy': home / '.gemini/config/mcp_config.json', 'opencode': config_home / 'opencode/opencode.jsonc'}


# --- validation ---------------------------------------------------------------

def check_mcp(raw: Any) -> dict[str, list[dict[str, Any]]]:
    """Validate `managed.mcp`: {harness: [item]} with unique, well-formed items."""
    if not isinstance(raw, dict) or set(raw) - set(HARNESSES):
        raise ProtocolError('managed mcp must map known harnesses to item lists')
    result: dict[str, list[dict[str, Any]]] = {}
    for harness, items in raw.items():
        if not isinstance(items, list):
            raise ProtocolError('managed mcp items must be an array')
        names: set[str] = set()
        for item in items:
            mcp_resolve.validate_item(item)
            if item['name'] in names:
                raise ProtocolError('duplicate MCP server name')
            names.add(item['name'])
        result[harness] = items
    return result


def check_owned(raw: Any) -> dict[str, list[str]]:
    """Validate the inventory's `mcp` ownership record."""
    if not isinstance(raw, dict) or set(raw) - set(HARNESSES):
        raise ProtocolError('invalid MCP inventory')
    for names in raw.values():
        if not isinstance(names, list) or any(not isinstance(n, str) or not NAME_RE.fullmatch(n) for n in names):
            raise ProtocolError('invalid MCP inventory')
    return {harness: sorted(set(names)) for harness, names in raw.items()}


def check_meta(meta: Any) -> None:
    """Validate the journalled description of an mcp_merge operation."""
    if (not isinstance(meta, dict) or set(meta) != {'harness', 'names'} or meta['harness'] not in HARNESSES
            or not isinstance(meta['names'], list)
            or any(not isinstance(n, str) or not NAME_RE.fullmatch(n) for n in meta['names'])):
        raise ProtocolError('invalid MCP journal record')


# --- reading and merging --------------------------------------------------------

def _read(path: Path) -> tuple[str | None, int]:
    if safefs.kind(path) == 'link':
        raise ProtocolError('symlinked MCP config')
    try:
        raw, mode = safefs.read_file(path)
    except FileNotFoundError:
        return None, DEFAULT_MODE
    if len(raw) > FILE_LIMIT:
        raise ProtocolError('MCP config too large')
    try:
        return raw.decode('utf-8'), mode
    except UnicodeDecodeError as exc:
        raise ProtocolError('MCP config is not UTF-8') from exc


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(safefs.read_bytes(path)).hexdigest()
    except FileNotFoundError:
        return None


def merge_text(harness: str, source: str, upsert: Mapping[str, Any], remove: set[str]) -> str:
    fmt, key = FORMATS[harness]
    if fmt == 'toml':
        return mcp_toml.edit_servers(source, upsert, remove)
    return mcp_json.edit_container(source, key, upsert, remove, jsonc=fmt == 'jsonc')


def restore_text(harness: str, current: str, before: str | None, names: list[str]) -> str:
    """Put each name back as `before` had it (or remove it if `before` did not have it); touch nothing else."""
    fmt, key = FORMATS[harness]
    if fmt == 'toml':
        blocks = mcp_toml.server_blocks(before) if before is not None else {}
        keep = {name: blocks[name] for name in names if name in blocks}
        result = mcp_toml.restore_servers(current, keep, set(names) - set(keep))
    else:
        jsonc = fmt == 'jsonc'
        prior = (mcp_json.read_container(before, key, jsonc=jsonc) if before is not None else None) or {}
        keep = {name: prior[name] for name in names if name in prior}
        result = mcp_json.edit_container(current, key, keep, set(names) - set(keep), jsonc=jsonc)
    return result


# --- writing ----------------------------------------------------------------------

def write_with(path: Path, compute: Callable[[str], str], *, delete_blank: bool = False) -> None:
    """Read, transform and atomically replace `path`; re-hash before the rename and retry the merge once."""
    for _ in range(2):
        text, mode = _read(path)
        digest = _digest(path)
        merged = compute(text if text is not None else '')
        if merged == (text or '') and (text is not None or not merged):
            return
        if _digest(path) != digest:
            continue
        if delete_blank and not merged.strip():
            storage.remove(path)
        else:
            storage.atomic_write(path, merged.encode('utf-8'), mode=mode)
        return
    raise ProtocolError('MCP config changed while being written')


def apply_op(operation: Mapping[str, Any]) -> None:
    write_with(Path(operation['path']), operation['compute'], delete_blank=bool(operation.get('delete_blank')))


def _before_text(state: Path, before: Mapping[str, Any]) -> str | None:
    if before['kind'] == 'missing':
        return None
    if before['kind'] != 'file':
        raise ProtocolError('MCP config was not a regular file')
    return safefs.read_bytes(Path(state) / before['backup']).decode('utf-8')


def inverse_op(state: Path, item: Mapping[str, Any]) -> dict[str, Any]:
    """A new mcp_merge operation that undoes the journalled one `item` for its owned names only."""
    meta = item['mcp']
    check_meta(meta)
    before = _before_text(state, item['before'])
    harness, names = meta['harness'], list(meta['names'])
    return {'action': ACTION, 'path': Path(item['path']), 'content': b'', 'mcp': meta,
            'delete_blank': before is None and FORMATS[harness][0] == 'toml',
            'compute': lambda current: restore_text(harness, current, before, names)}


def undo(state: Path, item: Mapping[str, Any]) -> None:
    apply_op(inverse_op(state, item))


# --- planning ------------------------------------------------------------------------

def resolve_desired(items: list[dict[str, Any]], variables: Mapping[str, str | None]) -> dict[str, dict[str, Any]]:
    resolved = ((item['name'], mcp_resolve.resolve_item(item, variables)) for item in items)
    return {name: spec for name, spec in resolved if spec is not None}


def plan(cfg: Any, mcp: Mapping[str, list[dict[str, Any]]] | None,
         old_owned: Mapping[str, list[str]]) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Operations and the next ownership record. Read-only; a malformed config fails the whole plan."""
    if mcp is None:
        return [], {harness: list(names) for harness, names in old_owned.items()}
    variables = mcp_resolve.resolve_vars(cfg.lookup, cfg.home)
    paths = cfg.mcp_paths
    operations: list[dict[str, Any]] = []
    owned: dict[str, list[str]] = {}
    for harness in HARNESSES:
        wanted = resolve_desired(mcp.get(harness, []), variables)
        previous = set(old_owned.get(harness, []))
        if wanted:
            owned[harness] = sorted(wanted)
        remove = previous - set(wanted)
        if not wanted and not remove:
            continue
        path = paths[harness]
        no_symlink_ancestors(path)
        text, mode = _read(path)
        merged = merge_text(harness, text or '', wanted, remove)
        if merged == (text or '') and (text is not None or not wanted):
            continue
        names = sorted(set(wanted) | remove)
        operations.append({'action': ACTION, 'path': path, 'content': merged.encode('utf-8'), 'mode': mode,
                           'mcp': {'harness': harness, 'names': names},
                           'compute': (lambda current, h=harness, w=wanted, r=remove: merge_text(h, current, w, r))})
    return operations, owned


def no_symlink_ancestors(path: Path) -> None:
    for parent in path.parents:
        if safefs.is_symlink(parent):
            raise ProtocolError('symlinked MCP config ancestor')


# --- drift -----------------------------------------------------------------------------

def _present(harness: str, text: str) -> Mapping[str, Any] | None:
    fmt, key = FORMATS[harness]
    if fmt == 'toml':
        return {name: None for name in mcp_toml.read_servers(text)}
    return mcp_json.read_container(text, key, jsonc=fmt == 'jsonc')


def _same(harness: str, text: str, name: str, spec: Mapping[str, Any], present: Mapping[str, Any]) -> bool:
    if FORMATS[harness][0] == 'toml':
        return mcp_toml.server_matches(text, name, spec)
    return json.dumps(present[name], sort_keys=True) == json.dumps(spec, sort_keys=True)


def drift(cfg: Any, mcp: Mapping[str, list[dict[str, Any]]]) -> tuple[list[str], list[str], list[str]]:
    """(changed, missing, paths): hub-owned servers that differ from, or are absent in, the harness configs.

    The manifest holds the raw specs with their placeholders; they are re-resolved against today's host
    environment, so an environment change reads as drift. Servers that resolve to nothing are not missing.
    """
    variables = mcp_resolve.resolve_vars(cfg.lookup, cfg.home)
    changed: list[str] = []
    missing: list[str] = []
    paths: list[str] = []
    for harness in HARNESSES:
        wanted = resolve_desired(mcp.get(harness, []), variables)
        if not wanted:
            continue
        path = cfg.mcp_paths[harness]
        try:
            text, _ = _read(path)
            present = _present(harness, text) if text is not None else None
        except (OSError, ProtocolError):
            text, present = '', {}
        if present is None:
            present = {}
        found = [f'{harness}:{name}' for name in sorted(wanted)]
        for name, label in zip(sorted(wanted), found):
            if name not in present:
                missing.append(label)
            elif not _same(harness, text or '', name, wanted[name], present):
                changed.append(label)
        if any(label in changed or label in missing for label in found):
            paths.append(str(path))
    return changed, missing, paths
