"""MCP server lists for ``managed.mcp``, derived from ``.rulesync/mcp.jsonc``.

The hub ships host-neutral specs with ``${VAR}`` placeholders; the receiver resolves them from its own
kstack env (see kstack_apply/mcp_resolve.py). The shapes below reproduce what rulesync and
``claude-home.py render-mcp`` emit today for each harness, so switching a host to hub ownership
(KSTACK_HUB_OWNS_MCP=1) does not change its MCP configuration.
"""
import json
from pathlib import Path

from . import HubError
from kstack_apply import mcp_apply
from kstack_apply.protocol import ProtocolError

SOURCE = '.rulesync/mcp.jsonc'
# profile harness -> MCP target. pi has no MCP config, so it never produces a list.
HARNESS_TARGETS = ('claude', 'codex', 'opencode', 'agy')
OPENCODE_TOKEN = 'Bearer {file:~/.config/splicedock/token}'  # OpenCode's own substitution, not a kstack placeholder


def strip_jsonc(text):
    """Drop // and /* */ comments and trailing commas, leaving string contents untouched."""
    out, i, n = [], 0, len(text)
    while i < n:
        char = text[i]
        if char == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith('//', i):
            while i < n and text[i] not in '\r\n':
                i += 1
        elif text.startswith('/*', i):
            end = text.find('*/', i + 2)
            if end < 0:
                raise HubError(f'{SOURCE}: unterminated comment')
            i = end + 2
        else:
            out.append(char)
            i += 1
    cleaned, result, k = ''.join(out), [], 0
    while k < len(cleaned):  # trailing commas, outside strings
        char = cleaned[k]
        if char == '"':
            j = k + 1
            while j < len(cleaned) and cleaned[j] != '"':
                j += 2 if cleaned[j] == '\\' else 1
            result.append(cleaned[k:j + 1])
            k = j + 1
            continue
        if char == ',':
            rest = cleaned[k + 1:].lstrip()
            if rest[:1] in ('}', ']'):
                k += 1
                continue
        result.append(char)
        k += 1
    return ''.join(result)


def _canonical(repo):
    path = Path(repo) / SOURCE
    if not path.is_file():
        return {}
    try:
        data = json.loads(strip_jsonc(path.read_text(encoding='utf-8')))
    except (OSError, ValueError) as exc:
        raise HubError(f'cannot read {SOURCE}') from exc
    servers = data.get('mcpServers') if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise HubError(f'{SOURCE} must hold an mcpServers object')
    return servers


def _splicedock(harness):
    if harness == 'agy':
        return {'name': 'splicedock', 'requires': ['KSTACK_SPLICEDOCK_AGY_URL', 'HOME'],
                'spec': {'type': 'stdio', 'command': '${HOME}/.local/bin/splicedock-stdio',
                         'args': ['${KSTACK_SPLICEDOCK_AGY_URL}']}}
    spec = {'type': 'http', 'url': '${KSTACK_SPLICEDOCK_MCP_URL}'}
    item = {'name': 'splicedock', 'requires': ['KSTACK_SPLICEDOCK_MCP_URL'], 'spec': spec}
    if harness == 'claude':
        spec['headersHelper'] = 'splicedock-headers'
    elif harness == 'codex':
        del spec['type']
        spec.update({'required': True, 'startup_timeout_sec': 30, 'bearer_token_env_var': 'SPLICEDOCK_MCP_TOKEN'})
        item['https_only'] = ['bearer_token_env_var']
    else:
        spec.update({'type': 'remote', 'enabled': True, 'headers': {'Authorization': OPENCODE_TOKEN}})
        item['https_only'] = ['headers']
    return item


def _herdr(harness):
    env = {'HERDR_MCP_HC': '${KSTACK_HERDR_HC}', 'HERDR_MCP_APP': '${KSTACK_HERDR_APP}'}
    optional = ['env.HERDR_MCP_HC', 'env.HERDR_MCP_APP']
    argv = ['${KSTACK_HERDR_MCP_JS}']
    if harness == 'opencode':
        spec = {'type': 'local', 'command': ['${KSTACK_NODE}', *argv], 'enabled': True, 'environment': env}
        optional = ['environment.HERDR_MCP_HC', 'environment.HERDR_MCP_APP']
    else:
        spec = {'command': '${KSTACK_NODE}', 'args': argv, 'env': env}
        if harness != 'codex':
            spec = {'type': 'stdio', **spec}
    return {'name': 'herdr', 'requires': ['KSTACK_HERDR_MCP_JS'], 'optional': optional, 'spec': spec}


def _static(name, canonical, harness):
    """A server with no host-specific parts: only command/args/env stdio servers are supported."""
    command, args, env = canonical.get('command'), canonical.get('args', []), canonical.get('env')
    extra = set(canonical) - {'command', 'args', 'env', 'type'}
    if not isinstance(command, str) or canonical.get('type', 'stdio') != 'stdio' or extra:
        raise HubError(f'{SOURCE}: server {name} needs a hub transform (only stdio command servers are static)')
    if harness == 'opencode':
        spec = {'type': 'local', 'command': [command, *args], 'enabled': True}
        if env:
            spec['environment'] = dict(env)
    else:
        spec = {'command': command}
        if args:
            spec['args'] = list(args)
        if env:
            spec['env'] = dict(env)
    return {'name': name, 'spec': spec}


def _item(name, canonical, harness):
    if name == 'splicedock':
        return _splicedock(harness)
    if name == 'herdr':
        return _herdr(harness)
    if not isinstance(canonical, dict):
        raise HubError(f'{SOURCE}: server {name} must be an object')
    return _static(name, canonical, harness)


def mcp_lists(repo, harnesses):
    """``managed.mcp`` for a profile, or ``{}`` when the repo defines no servers or the profile has no MCP harness."""
    servers = _canonical(repo)
    result = {}
    for harness in HARNESS_TARGETS:
        if harness in harnesses and servers:
            result[harness] = [_item(name, canonical, harness) for name, canonical in servers.items()]
    try:
        return mcp_apply.check_mcp(result) if result else {}
    except ProtocolError as exc:
        raise HubError(f'{SOURCE}: {exc}') from exc
