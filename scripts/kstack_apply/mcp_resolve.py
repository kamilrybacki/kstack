"""managed.mcp: item validation and the receiver-side placeholder allowlist.

The hub ships server specs with ``${VAR}`` placeholders; this module fills them
from the receiver's own environment (process env over the kstack env file) and
never from the bundle. The URL/herdr rules are a behaviour-identical port of
scripts/claude-home.py (``splicedock_url``, ``agy_url``, ``herdr_entry``), with
the receiver's injected HOME instead of ``Path.home()``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Mapping

from .protocol import ProtocolError

Lookup = Callable[[str], 'str | None']

ALLOWED = (
    'KSTACK_SPLICEDOCK_MCP_URL', 'KSTACK_SPLICEDOCK_AGY_URL', 'KSTACK_HERDR_MCP_JS',
    'KSTACK_HERDR_HC', 'KSTACK_HERDR_APP', 'KSTACK_NODE', 'HOME',
)
NAME_RE = re.compile(r'[A-Za-z0-9_-]{1,64}')
PROFILE_RE = re.compile(r'[a-zA-Z0-9_-]{1,64}')
PLACEHOLDER_RE = re.compile(r'\$\{([^}]*)\}')
ITEM_KEYS = frozenset({'name', 'spec', 'requires', 'optional', 'https_only'})


def _clean(value: 'str | None') -> 'str | None':
    value = (value or '').strip()
    if '\x00' in value or '\n' in value or '\r' in value:
        raise ProtocolError('mcp variable contains a control character')
    return value or None


def _expand(value: str, home: Path) -> str:
    value = value.replace('$HOME', str(home))
    if value == '~' or value.startswith(('~/', '~\\')):
        value = str(home) + value[1:]
    return value


def resolve_vars(lookup: Lookup, home: Path) -> dict:
    """Allowlisted variable values; ``None`` marks an unset variable."""
    base = _clean(lookup('KSTACK_SPLICEDOCK_URL'))
    base = base.rstrip('?') if base else None
    pinned = _clean(lookup('SPLICEDOCK_MCP_URL'))
    mcp_url = pinned or (f'{base}?profile=workspace' if base else None)
    profile = _clean(lookup('KSTACK_SPLICEDOCK_PROFILE_AGY')) or 'workspace'
    if not PROFILE_RE.fullmatch(profile):
        raise ProtocolError('bad KSTACK_SPLICEDOCK_PROFILE_AGY')
    if profile == 'workspace':
        agy_url = mcp_url
    else:
        agy_url = f'{base}?profile={profile}' if base else None

    def path_var(name: str) -> 'str | None':
        value = _clean(lookup(name))
        return _expand(value, home) if value else None

    values = {
        'KSTACK_SPLICEDOCK_MCP_URL': mcp_url,
        'KSTACK_SPLICEDOCK_AGY_URL': agy_url,
        'KSTACK_HERDR_MCP_JS': path_var('KSTACK_HERDR_MCP_JS'),
        'KSTACK_HERDR_HC': path_var('KSTACK_HERDR_HC'),
        'KSTACK_HERDR_APP': path_var('KSTACK_HERDR_APP'),
        'KSTACK_NODE': _clean(lookup('KSTACK_NODE')) or 'node',
        'HOME': str(home),
    }
    for value in values.values():
        _clean(value)
    return values


# --- validation --------------------------------------------------------------

def _placeholders(text: str) -> list:
    found = PLACEHOLDER_RE.findall(text)
    if text.count('${') != len(found):
        raise ProtocolError('unterminated mcp placeholder')
    for name in found:
        if name not in ALLOWED:
            raise ProtocolError(f'mcp placeholder ${{{name}}} is not allowed')
    return found


def _check_key(key) -> None:
    if not isinstance(key, str) or not key or '${' in key:
        raise ProtocolError('mcp spec keys must be plain strings')


def _check_value(value) -> None:
    if isinstance(value, str):
        _placeholders(value)
    elif isinstance(value, (bool, int)):
        return
    elif isinstance(value, list):
        for entry in value:
            if not isinstance(entry, str):
                raise ProtocolError('mcp spec lists hold strings only')
            _placeholders(entry)
    elif isinstance(value, dict):
        for key, entry in value.items():
            _check_key(key)
            if not isinstance(entry, str):
                raise ProtocolError('mcp spec objects hold strings only')
            _placeholders(entry)
    else:
        raise ProtocolError('unsupported mcp spec value type')


def _check_path(spec: dict, path) -> tuple:
    if not isinstance(path, str):
        raise ProtocolError('mcp path must be a string')
    parts = tuple(path.split('.'))
    if len(parts) > 2 or not all(parts):
        raise ProtocolError('mcp path must be key or key.subkey')
    top = spec.get(parts[0], None)
    if len(parts) == 1 and parts[0] not in spec:
        raise ProtocolError(f'mcp path {path!r} is not in the spec')
    if len(parts) == 2 and not (isinstance(top, dict) and parts[1] in top):
        raise ProtocolError(f'mcp path {path!r} is not in the spec')
    return parts


def validate_item(item) -> None:
    if not isinstance(item, dict) or not set(item) <= ITEM_KEYS or 'name' not in item or 'spec' not in item:
        raise ProtocolError('invalid mcp server item')
    if not isinstance(item['name'], str) or not NAME_RE.fullmatch(item['name']):
        raise ProtocolError('invalid mcp server name')
    spec = item['spec']
    if not isinstance(spec, dict) or not spec:
        raise ProtocolError('mcp spec must be a non-empty object')
    for key, value in spec.items():
        _check_key(key)
        _check_value(value)
    requires = item.get('requires', [])
    if not isinstance(requires, list) or any(name not in ALLOWED for name in requires):
        raise ProtocolError('mcp requires must list allowlisted variables')
    optional = item.get('optional', [])
    if not isinstance(optional, list):
        raise ProtocolError('mcp optional must be a list')
    for path in optional:
        _check_path(spec, path)
    https_only = item.get('https_only', [])
    if not isinstance(https_only, list):
        raise ProtocolError('mcp https_only must be a list')
    for key in https_only:
        if not isinstance(key, str) or key not in spec:
            raise ProtocolError('mcp https_only must name spec keys')


# --- resolution --------------------------------------------------------------

def _names(value) -> list:
    if isinstance(value, str):
        return PLACEHOLDER_RE.findall(value)
    if isinstance(value, list):
        return [name for entry in value for name in _names(entry)]
    if isinstance(value, dict):
        return [name for entry in value.values() for name in _names(entry)]
    return []


def _fill(value, variables: Mapping, server: str):
    if isinstance(value, str):
        def swap(match):
            resolved = variables[match.group(1)]
            if resolved is None:
                raise ProtocolError(f'mcp server {server}: ${{{match.group(1)}}} is unset on this host')
            return resolved
        return PLACEHOLDER_RE.sub(swap, value)
    if isinstance(value, list):
        return [_fill(entry, variables, server) for entry in value]
    if isinstance(value, dict):
        return {key: _fill(entry, variables, server) for key, entry in value.items()}
    return value


def _copy(spec: dict) -> dict:
    return {key: (dict(value) if isinstance(value, dict) else list(value) if isinstance(value, list) else value)
            for key, value in spec.items()}


def _drop_unset_optionals(spec: dict, paths: list, variables: Mapping) -> None:
    unset = {name for name, value in variables.items() if value is None}
    for path in paths:
        parts = path.split('.')
        holder = spec if len(parts) == 1 else spec.get(parts[0])
        if not isinstance(holder, dict) or parts[-1] not in holder:
            continue
        if unset.intersection(_names(holder[parts[-1]])):
            del holder[parts[-1]]
            if len(parts) == 2 and not holder:
                del spec[parts[0]]


def resolve_item(item: dict, variables: Mapping) -> 'dict | None':
    """The concrete server spec for this host, or ``None`` when ``requires`` is unmet."""
    if any(variables[name] is None for name in item.get('requires', [])):
        return None
    spec = _copy(item['spec'])
    _drop_unset_optionals(spec, item.get('optional', []), variables)
    resolved = _fill(spec, variables, item['name'])
    url = resolved.get('url')
    if not (isinstance(url, str) and url.startswith('https://')):
        for key in item.get('https_only', []):
            resolved.pop(key, None)
    return resolved
