"""Header, archive and envelope assembly, checked with the receiver's own validators."""
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import struct

from . import HubError
from .hooks import UPGRADE_NOTE, render_entries
from .mcp import mcp_lists
from .manifest import collect, exclusive_dirs, load_manifest
from .tarball import build_tar
from kstack_apply import protocol
from kstack_apply.merge import validate_entries
from kstack_apply.plugins import check_plugins

OPS = ('apply', 'status', 'plan', 'converge')
PLUGIN_HARNESSES = ('claude', 'codex')


@dataclass(frozen=True)
class Bundle:
    raw: bytes
    tar: bytes
    summary: dict = field(default_factory=dict)


def _check(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (protocol.ProtocolError, protocol.UnsafeTar, ValueError) as exc:
        raise HubError(f'rendered bundle rejected: {exc}') from exc


def _read_json(path, what):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise HubError(f'cannot read {what}') from exc


def _plugins_block(repo, harnesses, execute):
    """The profile's slice of plugins/manifest.json, or None when there is nothing to sync."""
    path = repo / 'plugins/manifest.json'
    if not path.is_file():
        return None
    manifest = _read_json(path, 'plugins/manifest.json')
    if not isinstance(manifest, dict):
        raise HubError('plugins/manifest.json must be an object')
    wanted = [h for h in PLUGIN_HARNESSES if h in harnesses]
    if not wanted:
        return None
    keep = {'version', 'npm', *wanted}
    filtered = {k: v for k, v in manifest.items() if k in keep or k not in {*PLUGIN_HARNESSES, 'npm', 'version'}}
    if not any(h in filtered for h in wanted):
        return None
    return _check(check_plugins, {'manifest': filtered, 'execute': bool(execute)})


AUTHORITATIVE_HOOKS_DIR = '.claude/hooks'


def _settings_keys(repo, plugins_block, execute, os_name='posix'):
    """Keys the hub owns in the claude settings.json. Only with the subscription flag (execute):
    hooks, enabledPlugins and extraKnownMarketplaces. Without it the host's additive merge stays in charge.
    The hooks are POSIX bash scripts, so a windows host gets no hooks key until windows hooks are defined."""
    keys = {}
    if not execute:
        return keys
    path = repo / 'claude-home/settings.json'
    if os_name == 'posix' and path.is_file():
        hooks = _read_json(path, 'claude-home/settings.json').get('hooks')
        if isinstance(hooks, dict):
            keys['hooks'] = hooks
    claude = (plugins_block or {}).get('manifest', {}).get('claude')
    if claude:
        keys['enabledPlugins'] = {pid: spec['enabled'] for pid, spec in claude.get('plugins', {}).items()}
        keys['extraKnownMarketplaces'] = {
            name: {'source': {'source': 'github', 'repo': spec['repo']}}
            for name, spec in claude.get('marketplaces', {}).items() if 'repo' in spec}
    return keys


AGENTS_FEATURE = 'opencode-agents-v1'
MCP_FEATURE = 'mcp-v1'
AGENTS_DIR = '.config/opencode/agent/'


def _gate_agents(files, features):
    """Drop OpenCode agent files for a receiver that cannot take them (its target check would refuse the bundle)."""
    if AGENTS_FEATURE in (features or ()):
        return files, []
    kept = [m for m in files if not m.target.startswith(AGENTS_DIR)]
    if len(kept) == len(files):
        return files, []
    return kept, [f'{UPGRADE_NOTE}: {len(files) - len(kept)} opencode agents not sent; the receiver lacks {AGENTS_FEATURE}']


def build_bundle(repo, profile, generation, issued_at, op='apply', plugins=False, features=None):
    """Build the signed-bundle input. `features` is what the receiver advertised in its preflight;
    without a feature the matching content is withheld, so an older receiver never gets a payload it rejects."""
    if op not in OPS:
        raise HubError('op must be apply, status, plan or converge')
    if type(generation) is not int or generation < 0:
        raise HubError('generation must be a non-negative integer')
    repo = Path(repo)
    os_name = profile.get('os', 'posix')
    notes = []
    if op == 'status':
        tar, managed = b'', {'entries': {}, 'files': [], 'symlinks': []}
    else:
        try:
            registry = json.loads((repo / 'hooks/registry.json').read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise HubError('cannot read hooks/registry.json') from exc
        entries, notes = render_entries(registry, profile['harnesses'], profile['home'],
                                        profile.get('kstack_root'), os_name, features)
        _check(validate_entries, entries)
        manifest = load_manifest(repo / 'hub/bundle.json')
        files, symlinks = collect(repo, manifest, profile['harnesses'], os_name)
        files, gate_notes = _gate_agents(files, features)
        notes = notes + gate_notes
        tar = build_tar(repo, [m.source for m in files + symlinks])
        _check(protocol.validate_tar, tar, windows=os_name == 'windows')
        managed = {'entries': entries,
                   'files': [{'source': m.source, 'target': m.target} for m in files],
                   'symlinks': [{'source': m.source, 'target': m.target} for m in symlinks],
                   'harnesses': list(profile['harnesses'])}
        exclusive = exclusive_dirs(manifest, profile['harnesses'], os_name)
        if not plugins or os_name != 'posix':  # authoritative hooks follow the flag and exist for posix only; rules stay exclusive
            exclusive = [target for target in exclusive if target != AUTHORITATIVE_HOOKS_DIR]
        if exclusive:
            managed['exclusive'] = exclusive
        # managed.mcp only goes to a receiver that advertises mcp-v1 (an older one rejects the unknown key).
        servers = mcp_lists(repo, profile['harnesses']) if MCP_FEATURE in (features or ()) else {}
        if servers:
            managed['mcp'] = servers
        block = _plugins_block(repo, profile['harnesses'], plugins)
        if block:
            managed['plugins'] = block
        if 'claude' in profile['harnesses']:
            keys = _settings_keys(repo, block, plugins, os_name)
            if keys:
                managed['settings'] = {'claude': {'mode': 'keys', 'keys': keys}}
    digest = 'sha256:' + hashlib.sha256(tar).hexdigest()
    header = {'v': 1, 'op': op, 'host': profile['host'], 'digest': digest, 'generation': generation,
              'issued_at': issued_at, 'managed': managed}
    raw = _check(protocol.canonical, header)
    if len(raw) > protocol.MAX_HEADER:
        raise HubError('header exceeds the size limit')
    _check(protocol.check_header, json.loads(raw), tar, profile['host'])
    # Everything the host is told to install, minus generation and issued_at: a change here must be
    # pushed even when the tar digest is the same (hook entries, harnesses, home).
    fingerprint = 'sha256:' + hashlib.sha256(_check(protocol.canonical, {
        'host': profile['host'], 'op': op, 'digest': digest, 'managed': managed})).hexdigest()
    # Must match kstack_apply.core.managed_identity: the receiver reports it as committed_identity.
    identity = hashlib.sha256(json.dumps({'digest': digest, 'managed': managed}, sort_keys=True,
                                         separators=(',', ':')).encode()).hexdigest()
    summary = {'host': profile['host'], 'op': op, 'generation': generation, 'digest': digest,
               'fingerprint': fingerprint, 'identity': identity,
               'files': len(managed['files']), 'symlinks': len(managed['symlinks']),
               'entries': {h: len(e) for h, e in managed['entries'].items()}, 'notes': notes,
               'mcp': {h: [i['name'] for i in items] for h, items in managed.get('mcp', {}).items()}}
    return Bundle(raw, tar, summary)


def envelope(bundle, signature):
    if not signature or len(signature) > protocol.MAX_SIGNATURE:
        raise HubError('signature size out of bounds')
    return (struct.pack('>I', len(bundle.raw)) + bundle.raw
            + struct.pack('>I', len(signature)) + signature + bundle.tar)
