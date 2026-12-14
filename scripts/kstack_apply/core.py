"""Validate complete plans, adopt legacy hooks, and execute journaled changes."""
from __future__ import annotations

import errno
import hashlib
import json
import ntpath
import os
import posixpath
import re
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import time

from . import fsretry, safefs, storage
from . import mcp_apply
from . import plugins as plugin_sync
from .adapters import EXTRA_HARNESSES, FEATURES, MERGE_HARNESSES, plan_extra
from .adapters import drift as adapters_drift
from .merge import HOOK_HARNESSES, SUPPORTED, MARKER, merge_settings, object_update, parse_json, validate_entries
from .protocol import ProtocolError, safe_name, validate_tar, extract_tar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import kstack_env


def no_symlink_ancestors(path, *, include_leaf=False):
    path = Path(path)
    for component in ((path,) if include_leaf else ()) + tuple(path.parents):
        if safefs.is_symlink(component):
            raise ProtocolError('symlinked install or state ancestor')
        if component.exists() and not component.is_dir() and component != path:
            raise ProtocolError('non-directory install ancestor')


DEFAULT_BACKUP_KEEP = 5

# Credentials, trust stores, sessions and history. No mapping may write, delete or own these.
SKILLS_DIR = '.claude/skills'
PROTECTED_HOME_PATHS = (
    '.ssh', '.gnupg', '.aws', '.kube', '.netrc', '.claude.json',
    '.claude/.credentials.json', '.claude/projects', '.claude/history.jsonl', '.claude/sessions',
    '.claude/todos', '.claude/shell-snapshots', '.claude/statsig',
    '.codex/auth.json', '.codex/sessions', '.codex/history.jsonl',
    '.gemini/oauth_creds.json', '.gemini/google_accounts.json', '.gemini/tmp', '.gemini/history',
    '.pi/agent/auth.json', '.pi/agent/sessions',
    '.local/share/opencode/auth.json', '.local/share/opencode/storage',
)

# Exclusive roots are fully owned and pruned, so they must sit at or below one of these install roots.
EXCLUSIVE_ALLOWED_HOME_ROOTS = (
    '.claude/agents', '.claude/commands', '.claude/rules', '.claude/hooks',
    '.codex/skills', '.codex/prompts', '.codex/rules', '.codex/agents',
    '.gemini/skills', '.gemini/commands', '.gemini/agents',
    '.pi/agent/skills', '.pi/agent/prompts', '.pi/agent/extensions',
    '.agents/skills', '.local/share/kstack',
)


FEATURES = (*FEATURES, 'mcp-v1')


class Config:
    def __init__(self, env, *, windows=None):
        self.env = env
        self.windows = os.name == 'nt' if windows is None else windows
        if not env.get('HOME') or not Path(env['HOME']).is_absolute():
            raise ProtocolError('an absolute HOME is required')
        self.home = Path(env['HOME'])
        self.config_home = Path(env.get('XDG_CONFIG_HOME') or self.home / '.config')
        self.state_home = Path(env.get('XDG_STATE_HOME') or self.home / '.local/state')
        for path in (self.home, self.config_home, self.state_home):
            if not path.is_absolute():
                raise ProtocolError('XDG paths must be absolute')
            no_symlink_ancestors(path, include_leaf=True)
        config = self.config_home / 'kstack/env'
        no_symlink_ancestors(config)
        if safefs.is_symlink(config):
            raise ProtocolError('symlinked config file')
        values = kstack_env.load_file(config)
        def get(name, default=None):
            return (env.get(name) or '').strip() or values.get(name) or default
        self.lookup = get
        self.host = get('KSTACK_HOST_ID')
        self.allowed = get('KSTACK_APPLY_ALLOWED_SIGNERS')
        self.state = Path(get('KSTACK_APPLY_STATE_DIR', str(self.state_home / 'kstack')))
        if not self.state.is_absolute():
            raise ProtocolError('state path must be absolute')
        no_symlink_ancestors(self.state, include_leaf=True)
        self.subscription = get('KSTACK_SUBSCRIPTION')
        node_dir = get('KSTACK_NODE_DIR')
        self.node_dir = node_dir if node_dir and (ntpath.isabs(node_dir) if self.windows else posixpath.isabs(node_dir)) else None
        try:
            self.backup_keep = max(1, int(get('KSTACK_BACKUP_KEEP', DEFAULT_BACKUP_KEEP)))
        except ValueError:
            self.backup_keep = DEFAULT_BACKUP_KEEP
        # Adopting a pi/opencode hooks file kstack did not write (the old file is backed up) is a local decision.
        self.adopt = (get('KSTACK_APPLY_ADOPT_GENERATED') or '').lower() in ('1', 'true')
        self.paths = {'claude': self.home / '.claude/settings.json', 'codex': self.home / '.codex/hooks.json',
                      'agy': self.home / '.gemini/config/hooks.json', 'pi': self.home / '.pi/agent/extensions/hooks-registry.ts',
                      'opencode': self.config_home / 'opencode/plugin/hooks-registry.js'}
        # The four MCP configs are fixed here; a bundle never names them.
        self.mcp_paths = mcp_apply.mcp_paths(self.home, self.config_home)

    def preflight(self):
        return {'os': os.name, 'python': sys.version.split()[0], 'home': str(self.home),
                'paths': {key: str(path) for key, path in self.paths.items()},
                'found': {key: path.exists() for key, path in self.paths.items()},
                'features': list(FEATURES)}

    def target(self, raw):
        if not isinstance(raw, str) or not raw or '\x00' in raw or '..' in Path(raw).parts:
            raise ProtocolError('invalid install target')
        if self.windows:
            anchor = Path(raw).anchor
            for part in Path(raw).parts:
                if part and part != anchor:
                    safe_name(part, windows=True)
        path = Path(os.path.abspath(self.opencode_agent_remap(raw) or self.home / raw))
        roots = (self.home, self.config_home, self.state_home)
        if not any(path != root and root in path.parents for root in roots):
            raise ProtocolError('target outside configured roots')
        if path == self.state or self.state in path.parents or path in self.state.parents:
            raise ProtocolError('target overlaps receiver state')
        if any(path == value or path in value.parents for value in (*self.paths.values(), *self.mcp_paths.values())):
            raise ProtocolError('target overlaps harness settings')
        opencode = self.config_home / 'opencode'
        if (path == opencode or opencode in path.parents) and not self.opencode_agent(path):
            raise ProtocolError('opencode changes are not supported (except agent/*.md)')
        for protected in map(self.home.joinpath, PROTECTED_HOME_PATHS):
            if path == protected or protected in path.parents:
                raise ProtocolError('target is a protected credential, session or trust path')
        if self.in_skills(path):
            raise ProtocolError('target is inside .claude/skills, which splicedock owns')
        no_symlink_ancestors(path)
        return path

    def opencode_agent(self, path):
        """True for a markdown file directly inside the opencode agent directory, the only opencode target allowed."""
        key = path_key(self.windows)
        agent = self.config_home / 'opencode/agent'
        return key(str(path.parent)) == key(str(agent)) and bool(path.stem) and path.suffix.lower() == '.md'

    def opencode_agent_remap(self, raw):
        """A relative `.config/opencode/agent/<name>` follows XDG_CONFIG_HOME when that is not ~/.config."""
        parts = Path(raw).parts
        if Path(raw).is_absolute() or parts[:3] != ('.config', 'opencode', 'agent') or len(parts) != 4:
            return None
        if self.config_home == self.home / '.config':
            return None
        return self.config_home / 'opencode/agent' / parts[3]

    def in_skills(self, path):
        skills = self.home / SKILLS_DIR
        return path == skills or skills in path.parents

    def exclusive_root(self, raw):
        path = self.target(raw)
        if path in (self.home / SKILLS_DIR).parents:
            raise ProtocolError('exclusive directory contains .claude/skills, which splicedock owns')
        for protected in map(self.home.joinpath, PROTECTED_HOME_PATHS):
            if path in protected.parents:
                raise ProtocolError('exclusive directory contains a protected path')
        if not any(path == allowed or allowed in path.parents for allowed in map(self.home.joinpath, EXCLUSIVE_ALLOWED_HOME_ROOTS)):
            raise ProtocolError('exclusive directory is not an approved install root')
        return path


def legacy_skills_entry(cfg, raw):
    return isinstance(raw, str) and cfg.in_skills(Path(os.path.abspath(raw)))


DIGEST_RE = re.compile(r'[0-9a-f]{64}')


def inventory(cfg):
    value = storage.read_json(cfg.state / 'inventory.json', {'files': [], 'symlinks': [], 'entries': {}, 'exclusive': []})
    if not isinstance(value, dict):
        raise ProtocolError('invalid managed inventory')
    for key in ('files', 'symlinks'):
        if not isinstance(value.get(key), list):
            raise ProtocolError('invalid managed inventory')
        # Entries a legacy hub recorded under .claude/skills are dropped, never pruned.
        value[key] = [raw for raw in value[key] if not legacy_skills_entry(cfg, raw)]
        for raw in value[key]:
            cfg.target(raw)
    if not isinstance(value.get('exclusive', []), list):
        raise ProtocolError('invalid managed inventory')
    value['exclusive'] = [raw for raw in value.get('exclusive', []) if not legacy_skills_entry(cfg, raw)]
    for raw in value['exclusive']:
        cfg.target(raw)
    if not isinstance(value.get('entries'), dict) or any(
            key not in HOOK_HARNESSES or not isinstance(commands, list) or any(not isinstance(cmd, str) for cmd in commands)
            for key, commands in value['entries'].items()):
        raise ProtocolError('invalid hook inventory')
    generated = value.get('generated', {})
    if not isinstance(generated, dict) or any(
            key not in EXTRA_HARNESSES or not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest)
            for key, digest in generated.items()):
        raise ProtocolError('invalid hook inventory')
    if 'mcp' in value:
        value['mcp'] = mcp_apply.check_owned(value['mcp'])
    return value


def legacy_commands(cfg):
    result = {key: set() for key in MERGE_HARNESSES}
    for root in {cfg.home / '.local/state', cfg.state_home}:
        path = root / MARKER / 'managed.json'
        no_symlink_ancestors(path)
        if safefs.is_symlink(path):
            raise ProtocolError('symlinked legacy inventory')
        value = storage.read_json(path, {})
        if not isinstance(value, dict):
            raise ProtocolError('invalid legacy managed state')
        # These are command lists, NOT file inventories. Never infer file ownership.
        for key in MERGE_HARNESSES:
            commands = value.get(key, [])
            if not isinstance(commands, list) or any(not isinstance(cmd, str) for cmd in commands):
                raise ProtocolError('invalid legacy command list')
            result[key].update(commands)
    return result


def check_managed(managed, cfg, members):
    required = {'files', 'entries', 'symlinks'}
    if not isinstance(managed, dict) or not required <= set(managed) or set(managed) - required - {'exclusive', 'settings', 'harnesses', 'plugins', 'mcp'}:
        raise ProtocolError('managed must contain files, entries and symlinks')
    if not isinstance(managed['files'], list) or not isinstance(managed['symlinks'], list):
        raise ProtocolError('managed files and symlinks must be arrays')
    if getattr(cfg, 'windows', os.name == 'nt') and managed['symlinks']:
        raise ProtocolError('symlinks are not supported on windows')
    harnesses = managed.get('harnesses', [])
    if not isinstance(harnesses, list) or not all(isinstance(h, str) and h for h in harnesses):
        raise ProtocolError('managed harnesses must be an array of names')
    validate_entries(managed['entries'])
    targets = []
    result = {'files': [], 'symlinks': [], 'entries': managed['entries']}
    for kind in ('files', 'symlinks'):
        for item in managed[kind]:
            if not isinstance(item, dict) or set(item) != {'source', 'target'}:
                raise ProtocolError('invalid managed path mapping')
            source = safe_name(item['source'])
            if source not in members:
                raise ProtocolError('managed source is absent from bundle')
            member = members[source]
            resolved = members.targets[source] if member.issym() or member.islnk() else source
            if kind == 'files' and (resolved not in members or not members[resolved].isfile()):
                raise ProtocolError('managed file source is not a regular file')
            target = cfg.target(item['target'])
            if any(target == old or target in old.parents or old in target.parents for old in targets):
                raise ProtocolError('duplicate or overlapping managed targets')
            targets.append(target)
            result[kind].append({'source': source, 'target': str(target)})
    exclusive = check_exclusive(managed.get('exclusive', []), cfg, targets)
    if exclusive:
        result['exclusive'] = exclusive
    settings = check_settings(managed.get('settings', {}), members)
    if settings:
        result['settings'] = settings
    if 'plugins' in managed:
        result['plugins'] = plugin_sync.check_plugins(managed['plugins'])
    if 'mcp' in managed:
        result['mcp'] = mcp_apply.check_mcp(managed['mcp'])
    return result


BROAD_DIRECTORIES = {('.local', 'share'), ('.local', 'state'), ('.local', 'bin')}


def check_exclusive(raw, cfg, targets):
    if not isinstance(raw, list):
        raise ProtocolError('exclusive must be an array')
    result = []
    for item in raw:
        path = cfg.exclusive_root(item)
        for root in (cfg.home, cfg.config_home, cfg.state_home):
            if root in path.parents:
                parts = path.relative_to(root).parts
                if len(parts) < 2 or (root == cfg.home and parts in BROAD_DIRECTORIES):
                    raise ProtocolError('exclusive directory is too broad')
        if any(path == old or path in old.parents or old in path.parents for old in map(Path, result)):
            raise ProtocolError('overlapping exclusive directories')
        if any(path == target or target in path.parents for target in targets):
            raise ProtocolError('exclusive directory overlaps a managed target')
        result.append(str(path))
    return sorted(result)


SETTINGS_KEYS = ('hooks', 'enabledPlugins', 'extraKnownMarketplaces')
SETTINGS_KEYS_LIMIT = 1024 * 1024


def check_settings_keys(harness, item):
    """Hub-supplied replacement values for an allowlisted set of top-level settings.json keys."""
    keys = item.get('keys')
    if harness != 'claude' or set(item) != {'mode', 'keys'} or not isinstance(keys, dict) or not keys:
        raise ProtocolError('invalid settings keys')
    if not set(keys) <= set(SETTINGS_KEYS) or not all(isinstance(value, dict) for value in keys.values()):
        raise ProtocolError('invalid settings keys')
    if len(json.dumps(keys)) > SETTINGS_KEYS_LIMIT:
        raise ProtocolError('settings keys are too large')
    return {'mode': 'keys', 'keys': keys}


def hook_commands(value):
    """Every ``command`` string found anywhere inside a hooks value."""
    if isinstance(value, dict):
        found = [value['command']] if isinstance(value.get('command'), str) else []
        return found + [c for item in value.values() for c in hook_commands(item)]
    if isinstance(value, list):
        return [c for item in value for c in hook_commands(item)]
    return []


def apply_keys(source, keys):
    """Replace whole top-level keys in settings JSON; returns ``(text, replaced, removed hook commands)``."""
    root = parse_json(source)
    if not isinstance(root.value, dict):
        raise ProtocolError('settings must be an object')
    changes, replaced, removed = {}, [], []
    for key in sorted(keys):
        node = root.get(key)
        if node is not None and node.value == keys[key]:
            continue
        replaced.append(key)
        changes[key] = json.dumps(keys[key], separators=(',', ':'))
        if key == 'hooks' and node is not None:
            removed = sorted(set(hook_commands(node.value)) - set(hook_commands(keys[key])))
    if not changes:
        return source, replaced, removed
    return source[:root.start] + object_update(root, changes) + source[root.end:], replaced, removed


def check_settings(raw, members):
    if not isinstance(raw, dict):
        raise ProtocolError('settings must be an object')
    result = {}
    for harness, item in raw.items():
        if not isinstance(item, dict) or item.get('mode') not in ('merge', 'authoritative', 'keys'):
            raise ProtocolError('invalid settings mode')
        if item['mode'] == 'keys':
            result[harness] = check_settings_keys(harness, item)
            continue
        if item['mode'] == 'merge':
            if set(item) != {'mode'}:
                raise ProtocolError('invalid settings mode')
            continue
        if harness not in SUPPORTED or set(item) != {'mode', 'source'}:
            raise ProtocolError('authoritative settings are not supported for this harness')
        source = safe_name(item['source'])
        if source not in members or not members[source].isfile() or members[source].size > 8 * 1024 * 1024:
            raise ProtocolError('authoritative settings source is not a bounded regular file')
        result[harness] = {'mode': 'authoritative', 'source': source}
    return result


def member_bytes(members, bundle, name):
    """Bytes and permission bits of a validated archive member, following links."""
    import io
    import tarfile
    source = members[name]
    resolved = members.targets[name] if source.issym() or source.islnk() else name
    with tarfile.open(fileobj=io.BytesIO(bundle), mode='r:') as archive:
        with archive.extractfile(members[resolved]) as content:
            return content.read(), members[resolved].mode & 0o777


def path_key(windows):
    """Comparison key for path strings: case and separators fold on Windows, identity elsewhere.

    Only for comparing. What is stored (inventory, journal) keeps the spelling it was written with.
    """
    return ntpath.normcase if windows else (lambda path: path)


def build_plan(managed, cfg, members, bundle, old):
    """Everything here is read-only. This must succeed before creating state."""
    desired = check_managed(managed, cfg, members)
    previous = legacy_commands(cfg)
    operations, merged, pruned = [], [], []
    next_inventory = {'files': [], 'symlinks': [], 'entries': {}, 'exclusive': desired.get('exclusive', [])}
    windows = getattr(cfg, 'windows', os.name == 'nt')
    key = path_key(windows)
    owned = {key(path): path for path in (*old['files'], *old['symlinks'])}
    for kind in ('files', 'symlinks'):
        for item in desired[kind]:
            target = Path(item['target'])
            if kind == 'files':
                data, mode = member_bytes(members, bundle, item['source'])
            elif any(Path(root) in target.parents for root in next_inventory['exclusive']):
                resolved = members.targets.get(item['source'], item['source'])
                if members[resolved].isdir():
                    raise ProtocolError('a directory symlink cannot be installed inside an exclusive directory')
            present = safefs.kind(target)
            if present != 'missing' and key(str(target)) not in owned:
                # Adopt an unowned regular file whose bytes already match: no write.
                if kind == 'files' and present == 'file' and safefs.read_bytes(target) == data:
                    next_inventory[kind].append(str(target))
                    continue
                # Any other unowned file is overwritten; the journal snapshots it first.
                if present == 'dir':
                    raise ProtocolError('refusing to overwrite directory')
                if present == 'link':
                    raise ProtocolError('refusing to overwrite unmanaged target')
            if present in ('dir', 'special'):
                raise ProtocolError('refusing to overwrite directory')
            next_inventory[kind].append(str(target))
            if kind == 'files':
                operations.append({'action': 'write', 'path': target, 'content': data, 'mode': mode})
            else:
                digest = 'sha256:' + hashlib.sha256(bundle).hexdigest()
                link = cfg.state / 'releases' / storage.release_name(digest) / item['source']
                operations.append({'action': 'symlink', 'path': target, 'target': str(link)})
    wanted = set(next_inventory['files']) | set(next_inventory['symlinks'])
    wanted_keys = {key(path) for path in wanted}
    for target in sorted(path for name, path in owned.items() if name not in wanted_keys):
        path = cfg.target(target)
        present = safefs.kind(path)
        if present != 'missing':
            if present in ('dir', 'special'):
                raise ProtocolError('refusing to prune directory')
            operations.append({'action': 'delete', 'path': path})
            pruned.append(str(path))
    scheduled = {str(op['path']) for op in operations if op['action'] == 'delete'}
    for root in next_inventory['exclusive']:
        for path in exclusive_extras(Path(root), wanted | scheduled, windows=windows):
            operations.append({'action': 'delete', 'path': path})
            pruned.append(str(path))
    deleted = {str(op['path']) for op in operations if op['action'] == 'delete'}
    for root in next_inventory['exclusive']:
        for path in exclusive_empty_dirs(Path(root), deleted, wanted, windows=windows):
            operations.append({'action': 'rmdir', 'path': path})
            pruned.append(str(path))
    authoritative = desired.get('settings', {})
    for harness in SUPPORTED:
        path = cfg.paths[harness]
        no_symlink_ancestors(path)
        if safefs.kind(path) == 'link':
            raise ProtocolError('symlinked harness settings')
        try:
            raw, current_mode = safefs.read_file(path)
            source = raw.decode('utf-8')
        except FileNotFoundError:
            source, current_mode = '{}', 0o600
        if len(source.encode()) > 8 * 1024 * 1024:
            raise ProtocolError('harness settings too large')
        base, commands = source, previous[harness] | set(old['entries'].get(harness, []))
        if harness in authoritative and authoritative[harness]['mode'] == 'keys':
            keys = authoritative[harness]['keys']
            base = apply_keys(source, keys)[0]
            if 'hooks' in keys:
                commands = set()
        elif harness in authoritative:
            base = member_bytes(members, bundle, authoritative[harness]['source'])[0].decode('utf-8')
            commands = set()
        after, next_commands, removed = merge_settings(base, desired['entries'].get(harness, []), commands, harness, windows=os.name == 'nt')
        next_inventory['entries'][harness] = next_commands
        if after != source:
            operations.append({'action': 'merge', 'path': path, 'content': after.encode(), 'mode': current_mode})
            merged.append(harness)
        # Report stale commands; replacements remain merges rather than prunes.
        pruned.extend(harness + ':' + item['event'] for item in removed if item['command'] not in next_commands)
    extra_ops, extra_entries, extra_merged, extra_digests = plan_extra(cfg, desired, old, previous, windows, no_symlink_ancestors)
    operations.extend(extra_ops)
    next_inventory['entries'].update(extra_entries)
    if extra_digests:
        next_inventory['generated'] = extra_digests
    merged.extend(extra_merged)
    mcp_operations, mcp_owned = mcp_apply.plan(cfg, desired.get('mcp'), old.get('mcp', {}))
    operations.extend(mcp_operations)
    if mcp_owned:
        next_inventory['mcp'] = mcp_owned
    return desired, next_inventory, operations, merged, pruned


class BudgetExceeded(ProtocolError):
    """A bounded scan ran out of its shared entry or byte budget."""


def merges_by_key(operations, windows):
    """Index the freshly planned merge operations by comparison key (case-folded on Windows)."""
    pkey = path_key(windows)
    return {pkey(str(item['path'])): item for item in operations if item['action'] == 'merge'}


def take_merge(fresh_merges, path, windows):
    """Remove and return the fresh merge for `path`, however the journal spelled its case; None if absent."""
    return fresh_merges.pop(path_key(windows)(str(path)), None)


def find_op(ops, path, windows):
    """The journalled operation for `path`, matched on the comparison key; None if absent."""
    pkey = path_key(windows)
    return next((item for item in ops if pkey(str(item['path'])) == pkey(str(path))), None)


def exclusive_extras(root, keep, limit=10000, budget=None, *, windows=False):
    """Regular files and links under root that are not in keep. Never follows links.

    `budget` is a shared one-element list holding the entries still allowed, so several roots draw on one limit.
    """
    info = safefs.lstat(root)
    if info is None:
        return []
    if safefs.is_link_info(info):
        raise ProtocolError('symlinked exclusive directory')
    if not stat.S_ISDIR(info.st_mode):
        raise ProtocolError('exclusive target is not a directory')
    remaining = budget if budget is not None else [limit]
    extras = []
    for entry in safefs.walk(root):
        remaining[0] -= 1
        if remaining[0] < 0:
            if budget is not None:
                raise BudgetExceeded('exclusive directory scan budget exhausted')
            raise ProtocolError('exclusive directory too large')
        if entry.is_dir():
            continue
        if entry.is_link():
            if entry.link_is_dir():
                raise ProtocolError('refusing symlinked directory inside exclusive directory')
            extras.append(entry.path)
        elif entry.is_file():
            extras.append(entry.path)
        else:
            raise ProtocolError('refusing special file inside exclusive directory')
    key = path_key(windows)
    kept = {key(str(path)) for path in keep}
    return sorted(path for path in extras if key(str(path)) not in kept)


def exclusive_empty_dirs(root, deleted, wanted, limit=10000, *, windows=False):
    """Directories under root (never root itself) that are empty once `deleted` is gone, deepest first.

    A directory counts as occupied when any entry that is not being deleted, or any path in `wanted`,
    lies under it. Links are leaves (lstat only), so a link to a directory is never followed.
    """
    info = safefs.lstat(root)
    if info is None or not stat.S_ISDIR(info.st_mode) or safefs.is_link_info(info):
        return []
    key = path_key(windows)
    gone = {key(str(path)) for path in deleted}
    directories, occupied = set(), set()

    def occupy(path):
        for parent in Path(path).parents:
            if parent == root or root not in parent.parents:
                break
            occupied.add(parent)

    remaining = limit
    for entry in safefs.walk(root):
        remaining -= 1
        if remaining < 0:
            raise ProtocolError('exclusive directory too large')
        path = Path(entry.path)
        if entry.is_dir():
            directories.add(path)
        elif key(str(path)) not in gone:
            occupy(path)
    for path in wanted:
        if root in Path(path).parents:
            occupy(path)
    removable = directories - occupied
    return sorted(removable, key=lambda path: (-len(path.parts), str(path)))


def exclusive_membership(current):
    """Files under each exclusive root before an apply, so a rollback removes only what appeared afterwards.

    A root that cannot be listed within the limits maps to None, which makes a rollback leave that root alone.
    """
    membership = {}
    for root in current.get('exclusive', []):
        try:
            membership[root] = [str(path) for path in exclusive_extras(Path(root), set())]
        except (ProtocolError, BudgetExceeded, OSError):
            membership[root] = None
    return membership


CHUNK = 1 << 20
DRIFT_BYTE_LIMIT = 256 << 20


def open_regular(path):
    """Open a regular file without following links or blocking on a FIFO; anything else is an OSError."""
    return safefs.open_regular(path)


def same_content(left, right, chunk=CHUNK):
    """Compare two regular files in chunks without loading either whole."""
    with open_regular(left) as one, open_regular(right) as two:
        while True:
            a, b = one.read(chunk), two.read(chunk)
            if a != b:
                return False
            if not a:
                return True


def tree_signature(root):
    """Relative path -> (kind, mode, content digest or link target) for a release tree. Never follows links."""
    result = {}
    for entry in safefs.walk(root):
        key, mode = entry.relative, entry.mode
        if entry.is_link():
            result[key] = ('link', 0, entry.readlink())
        elif entry.is_dir():
            result[key] = ('dir', mode & 0o777, '')
        elif not entry.is_file():
            # A FIFO, socket or device is cache damage; never open it.
            result[key] = ('special', mode & 0o777, '')
        else:
            digest = hashlib.sha256()
            with entry.open() as handle:
                for block in iter(lambda: handle.read(CHUNK), b''):
                    digest.update(block)
            result[key] = ('file', mode & 0o777, digest.hexdigest())
    return result


STALE_PREFIX = '.stale-'


def exchange_directories(first, second):
    """Atomically swap two directories (Linux renameat2 RENAME_EXCHANGE). OSError when unsupported."""
    import ctypes
    import ctypes.util
    libc = ctypes.CDLL(ctypes.util.find_library('c') or None, use_errno=True)
    call = getattr(libc, 'renameat2', None)
    if call is None or not sys.platform.startswith('linux'):
        raise OSError(errno.ENOSYS, 'renameat2 unavailable')
    at_fdcwd, rename_exchange = -100, 2
    if call(at_fdcwd, os.fsencode(first), at_fdcwd, os.fsencode(second), rename_exchange) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


UNSUPPORTED_EXCHANGE = (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP)


def replace_release(release, temporary, releases):
    """Publish `temporary` as `release` with one atomic exchange; the release path never disappears.

    There is no non-atomic fallback. When the exchange is unsupported or fails, the repair is refused
    and the old release stays in place.
    """
    try:
        exchange_directories(Path(temporary), Path(release))
    except OSError as exc:
        if exc.errno in UNSUPPORTED_EXCHANGE:
            raise ProtocolError('atomic release exchange (renameat2 RENAME_EXCHANGE) is required; repair refused') from exc
        raise


def recover_releases(releases):
    """Restore a release that an older receiver's interrupted swap parked, and drop finished leftovers."""
    releases = Path(releases)
    if safefs.kind(releases) != 'dir':
        return
    for entry in safefs.listdir(releases):
        stale = releases / entry
        if not entry.startswith(STALE_PREFIX) or safefs.kind(stale) != 'dir':
            continue
        name = entry[len(STALE_PREFIX):]
        if not name or safefs.kind(releases / name) != 'missing':
            safefs.remove_tree(stale)
        else:
            safefs.rename_at(stale, releases / name)


def trees_equal(left, right):
    return tree_signature(left) == tree_signature(right)


def release_referent(release, source, hops=16):
    """Follow symlinks inside the release to the entry a file source really names, or None.

    Every candidate, the initial source included, must sit inside the release before it is looked up.
    """
    release, current = Path(release), Path(os.path.normpath(source))
    for _ in range(hops):
        if release != current and release not in current.parents:
            return None
        info = safefs.lstat(current)
        if info is None:
            return None
        if not safefs.is_link_info(info):
            return current
        current = Path(os.path.normpath(current.parent / safefs.readlink(current)))
    return None


def compare_files(owned, expected, remaining, chunk=CHUNK, *, windows=None):
    """Compare two files through open handles. Return (verdict, bytes_used); verdict is same, different or over.

    The kinds, modes and sizes come from fstat on the handles, and the byte budget is enforced while reading.
    On Windows the mode bits are synthetic (chmod only toggles read-only), so they are not compared.
    """
    if windows is None:
        windows = os.name == 'nt'
    with open_regular(owned) as one, open_regular(expected) as two:
        left, right = os.fstat(one.fileno()), os.fstat(two.fileno())
        if not (stat.S_ISREG(left.st_mode) and stat.S_ISREG(right.st_mode)):
            return 'different', 0
        if not windows and (left.st_mode & 0o777) != (right.st_mode & 0o777):
            return 'different', 0
        if left.st_size != right.st_size:
            return 'different', 0
        if left.st_size > remaining:
            return 'over', 0
        used = 0
        while used < left.st_size:
            a, b = one.read(min(chunk, left.st_size - used)), two.read(min(chunk, left.st_size - used))
            if a != b:
                return 'different', used + max(len(a), len(b))
            if not a:
                return 'different', used
            used += len(a)
        return 'same', used


def drift(cfg, old, active, limit=10000, byte_limit=DRIFT_BYTE_LIMIT):
    """Return (paths, incomplete); see drift_scan for the files left unchecked."""
    found, incomplete, _ = drift_scan(cfg, old, active, limit, byte_limit)
    return found, incomplete


def drift_scan(cfg, old, active, limit=10000, byte_limit=DRIFT_BYTE_LIMIT):
    """Return (paths, incomplete, unchecked): owned paths that differ from the active manifest plus extras in exclusive dirs.

    Read-only. Entries and compared bytes draw on one shared budget; running out sets incomplete, stops all
    reading, and lists every path not examined in unchecked.
    """
    if not active:
        return [], False, []
    name = storage.release_name(active)
    committed = storage.last_record(cfg.state)
    identity = committed.get('identity') if committed and committed.get('digest') == active else None
    manifest_path = cfg.state / 'manifests' / ((identity or name) + '.json')
    manifest = storage.read_json(manifest_path)
    release = cfg.state / 'releases' / name
    if not isinstance(manifest, dict):
        return [str(manifest_path)], False, []
    if safefs.kind(release) != 'dir':
        return [str(release)], False, []
    found, incomplete, unchecked, exhausted = [], False, [], False
    entries, spent = [limit], 0
    windows = getattr(cfg, 'windows', os.name == 'nt')
    for item in manifest.get('files', []):
        entries[0] -= 1
        if entries[0] < 0 or exhausted:
            incomplete = True
            unchecked.append(item['target'])
            continue
        path = Path(item['target'])
        try:
            source = release_referent(release, release / item['source'])
            if source is None:
                found.append(str(path))
                continue
            verdict, used = compare_files(path, source, byte_limit - spent, windows=windows)
            spent += used
            if verdict == 'over':
                incomplete = exhausted = True
                unchecked.append(str(path))
            elif verdict == 'different':
                found.append(str(path))
        except (OSError, ProtocolError):
            found.append(str(path))
    for item in manifest.get('symlinks', []):
        entries[0] -= 1
        if entries[0] < 0:
            incomplete = True
            unchecked.append(item['target'])
            continue
        path = Path(item['target'])
        try:
            if safefs.readlink(path) != str(release / item['source']):
                found.append(str(path))
        except (OSError, ProtocolError):
            found.append(str(path))
    wanted = {item['target'] for kind in ('files', 'symlinks') for item in manifest.get(kind, [])}
    for root in old.get('exclusive', []):
        if incomplete and entries[0] < 0:
            unchecked.append(root)
            continue
        try:
            found.extend(str(path) for path in exclusive_extras(Path(root), wanted, budget=entries, windows=windows))
        except BudgetExceeded:
            incomplete = True
            unchecked.append(root)
        except ProtocolError:
            found.append(root)
    if isinstance(manifest.get('mcp'), dict):
        found.extend(mcp_apply.drift(cfg, manifest['mcp'])[2])
    found.extend(adapters_drift(cfg, old, no_symlink_ancestors))
    return sorted(set(found)), incomplete, sorted(set(unchecked))


def mcp_status(cfg, active):
    """Read-only `mcp_changed` / `mcp_missing` ("harness:name") against the committed manifest's raw specs."""
    result = {'mcp_changed': [], 'mcp_missing': []}
    if not active:
        return result
    committed = storage.last_record(cfg.state)
    identity = committed.get('identity') if committed and committed.get('digest') == active else None
    manifest = storage.read_json(cfg.state / 'manifests' / ((identity or storage.release_name(active)) + '.json'))
    if isinstance(manifest, dict) and isinstance(manifest.get('mcp'), dict):
        result['mcp_changed'], result['mcp_missing'], _ = mcp_apply.drift(cfg, manifest['mcp'])
    return result


def candidates(cfg, owned):
    result = []
    key = path_key(getattr(cfg, 'windows', os.name == 'nt'))
    owned_keys = {key(str(path)) for path in owned}
    directories = {cfg.home / '.local/bin', cfg.config_home / 'jev/fragments', cfg.config_home / 'systemd/user',
                   cfg.home / '.config/jev/fragments', cfg.home / '.config/systemd/user'}
    for directory in sorted(directories):
        no_symlink_ancestors(directory, include_leaf=True)
        for name, entry_kind, detail in safefs.survey(directory, 1024 * 1024, 2048):
            path = directory / name
            if key(str(path)) in owned_keys:
                continue
            if entry_kind == 'link':
                target, dangling = Path(detail[0]), detail[1]
                if not target.is_absolute():
                    target = path.parent / target
                if dangling and any(part in ('kstack', 'cellarette', 'dotfiles') for part in target.parts):
                    result.append({'path': str(path), 'reason': 'dangling checkout symlink outside managed inventory'})
            elif b'dotfiles-hooks-registry' in detail or (b'AUTO-GENERATED' in detail and b'kstack' in detail):
                # Conservative, bounded generated-file identification; no contents leave this function.
                result.append({'path': str(path), 'reason': 'managed-looking file outside managed inventory'})
    return result


def metadata_operations(cfg, next_inventory, active, last_good):
    return [
        {'action': 'write', 'path': cfg.state / 'inventory.json', 'content': json.dumps(next_inventory).encode()},
        {'action': 'write', 'path': cfg.state / 'active', 'content': (active + '\n').encode()},
        {'action': 'write', 'path': cfg.state / 'last-good', 'content': ((last_good or '') + '\n').encode()},
        {'action': 'write', 'path': cfg.state / 'staged', 'content': b'', 'intermediate_content': (active + '\n').encode()},
    ]


def managed_identity(digest, managed):
    """Identity of one signed (archive, policy) pair: the same archive can ship under different policies."""
    canonical = json.dumps({'digest': digest, 'managed': managed}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode()).hexdigest()


def read_digest(path):
    try:
        value = safefs.read_text(path).strip()
    except FileNotFoundError:
        return None
    return value or None


def pinned_by_transactions(cfg):
    """Release names and manifest identities that retained or pending transactions still need."""
    records = storage.journal_records(cfg.state)[-cfg.backup_keep:]
    pending = storage.read_json(cfg.state / 'pending.json')
    if isinstance(pending, dict):
        records.append(pending)
    releases, identities = set(), set()
    for record in records:
        for key in ('digest', 'before_current'):
            value = record.get(key)
            if isinstance(value, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', value):
                releases.add(storage.release_name(value))
        identities.update(value for value in (record.get('identity'), record.get('before_identity')) if isinstance(value, str))
        releases |= restorable_pointer_releases(cfg, record)
    return releases, identities


def restorable_pointer_releases(cfg, record):
    """Release names that restoring this record would put back as active or last-good."""
    names = set()
    for operation in record.get('ops') or []:
        try:
            leaf = Path(operation['path']).name
            saved = operation['before']
            if Path(operation['path']).parent != cfg.state or leaf not in ('active', 'last-good') or saved['kind'] != 'file':
                continue
            backup = Path(saved['backup'])
            if backup.is_absolute() or '..' in backup.parts or backup.parts[:1] != ('backups',):
                continue
            digest = safefs.read_text(cfg.state / backup).strip()
        except (KeyError, TypeError, OSError, ValueError, ProtocolError):
            continue
        if re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            names.add(storage.release_name(digest))
    return names


def gc_releases(cfg):
    kept = set()
    for name in ('active', 'last-good', 'staged'):
        try:
            digest = safefs.read_text(cfg.state / name).strip()
            if digest:
                if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
                    raise ProtocolError('invalid local release digest')
                kept.add(storage.release_name(digest))
        except FileNotFoundError:
            pass
    pinned_releases, pinned_identities = pinned_by_transactions(cfg)
    kept |= pinned_releases
    root = cfg.state / 'releases'
    if safefs.kind(root) == 'dir':
        for name in safefs.listdir(root):
            if name not in kept:
                safefs.remove_tree(root / name)
    skipped = []
    manifests = cfg.state / 'manifests'
    if safefs.kind(manifests) == 'dir':
        for name in safefs.listdir(manifests):
            # A legacy manifest is keyed by release name and lives as long as its release.
            if Path(name).stem not in pinned_identities and Path(name).stem not in kept:
                # Manifests are plain files: a directory here is foreign, so it is reported and kept.
                if not safefs.unlink_leaf(manifests / name):
                    skipped.append(str(manifests / name))
    prune_backups(cfg)
    return skipped


def prune_backups(cfg):
    """Keep the backups of the last N committed transactions and of any pending one."""
    storage.settle(cfg.state)
    root = cfg.state / 'backups'
    if safefs.kind(root) != 'dir':
        return
    committed = storage.journal_ids(cfg.state)
    keep = set(committed[-cfg.backup_keep:])
    pending = storage.read_json(cfg.state / 'pending.json')
    if isinstance(pending, dict) and isinstance(pending.get('id'), str):
        keep.add(pending['id'])
    for name in safefs.listdir(root):
        if name not in keep:
            safefs.remove_tree(root / name)


def validate_record(cfg, record):
    if not isinstance(record, dict) or type(record.get('generation')) is not int or not isinstance(record.get('ops'), list):
        raise ProtocolError('invalid recovery journal')
    metadata = {cfg.state / name for name in ('inventory.json', 'active', 'last-good', 'staged')}
    metadata.update(cfg.paths.values())
    for operation in record['ops']:
        if not isinstance(operation, dict) or not isinstance(operation.get('path'), str):
            raise ProtocolError('invalid recovery journal')
        recorded = operation['path']
        if not os.path.isabs(recorded) or os.path.normpath(recorded) != recorded:
            raise ProtocolError('recovery journal path must be absolute and normalized')
        path = Path(recorded)
        if operation.get('action') == 'mcp_merge':
            mcp_apply.check_meta(operation.get('mcp'))
            if cfg.mcp_paths[operation['mcp']['harness']] != path:
                raise ProtocolError('MCP journal record names an unexpected path')
        elif path not in metadata and path.parent != cfg.state / 'manifests':
            cfg.target(str(path))
        no_symlink_ancestors(path)
        before = operation['before']
        if before['kind'] == 'dir':
            if operation.get('action') not in ('rmdir', 'mkdir') or type(before.get('mode')) is not int or not 0 <= before['mode'] <= 0o7777:
                raise ProtocolError('invalid recovery directory record')
        if before['kind'] == 'file':
            backup = Path(before['backup'])
            if backup.is_absolute() or '..' in backup.parts or not backup.parts or backup.parts[0] != 'backups':
                raise ProtocolError('invalid recovery backup path')
            backup = cfg.state / backup
            no_symlink_ancestors(backup)
            if safefs.kind(backup) != 'file':
                raise ProtocolError('missing or unsafe recovery backup')


def restore_operation(cfg, path, before, action=None):
    if before['kind'] == 'dir':
        return {'action': 'mkdir', 'path': path, 'mode': before['mode']}
    if before['kind'] == 'missing':
        # Undoing a recreated directory removes the (empty) directory, never a file in its place.
        return {'action': 'rmdir' if action == 'mkdir' else 'delete', 'path': path}
    if before['kind'] == 'symlink':
        return {'action': 'symlink', 'path': path, 'target': before['target']}
    return {'action': 'write', 'path': path, 'content': safefs.read_bytes(cfg.state / before['backup']), 'mode': before['mode']}


def journaled_restore(cfg, record, windows):
    """Restore a committed record's before-state as a new transaction.

    The transaction snapshots whatever is on disk first, so later local edits are kept in backups.
    """
    operations = [mcp_apply.inverse_op(cfg.state, item) if item.get('action') == 'mcp_merge'
                  else restore_operation(cfg, Path(item['path']), item['before'], item.get('action'))
                  for item in reversed(record['ops'])]
    header = {'op': 'recover', 'generation': storage.generation(cfg.state), 'digest': record['before_current']}
    transaction = storage.Transaction(cfg.state, header, operations, windows=windows)
    # The journal record of this transaction is the recovery marker: it commits atomically with it.
    transaction.record['recovers'] = record['id']
    transaction.record['identity'] = record.get('before_identity')
    # The record carries the restored generation, so the journal tail and the status agree after a recover.
    restored = storage.live_before(cfg.state, record['id'])
    transaction.record['generation'] = restored['generation'] if restored else 0
    transaction.apply()


def committed_fields(cfg, committed, pointer):
    """Committed state comes from the journal tail only. The pointer is reported apart, with a pending flag."""
    digest = committed.get('digest') if committed else None
    pending = (cfg.state / 'pending.json').exists()
    return {'committed_generation': committed['generation'] if committed else 0,
            'committed_identity': committed.get('identity') if committed else None,
            'committed_digest': digest,
            'active_pointer_digest': pointer,
            'publication_pending': bool(pending or pointer != digest)}


def run_plugins(cfg, plugins, windows):
    """Post-commit plugin reconcile. A crash here is reported as drift: the file commit already happened."""
    try:
        env = {key: value for key, value in cfg.env.items() if key != 'KSTACK_NODE_DIR'}
        if cfg.node_dir:
            env['KSTACK_NODE_DIR'] = cfg.node_dir
        return plugin_sync.reconcile(plugins, cfg.home, cfg.state, env=env, windows=windows)
    except Exception as error:  # noqa: BLE001 - never turn a committed apply into an error
        return {'execute': plugins['execute'], 'plan': [], 'results': [], 'version_ahead': [],
                'drift': [{'harness': 'all', 'kind': 'step_failed', 'target': 'reconcile',
                           'detail': type(error).__name__}]}


ATTEMPT_FILE = 'plugins-attempt.json'


def record_plugins_attempt(cfg, identity, report):
    """Remember which plugin steps failed for this manifest, so the hub does not re-push a hopeless bundle.

    Best effort: a write failure here must never turn a committed apply into an error."""
    try:
        drift = plugin_sync.blocking_drift(report.get('drift', []))
        path = cfg.state / ATTEMPT_FILE
        if not report.get('execute') or not drift:
            safefs.remove_tree(path)
            return
        failed = sorted({(item['harness'], item['kind'], item['target']) for item in drift})
        payload = {'identity': identity, 'at': time.time(),
                   'failed': [{'harness': h, 'kind': k, 'target': t} for h, k, t in failed]}
        storage.atomic_write(path, json.dumps(payload).encode())
    except Exception:  # noqa: BLE001 - see docstring
        return


def plugins_attempt(cfg, committed):
    """The last attempt for the committed manifest, with its age computed on this host; ``None`` when unknown."""
    identity = committed.get('identity') if committed else None
    stored = storage.read_json(cfg.state / ATTEMPT_FILE)
    if not identity or not isinstance(stored, dict) or stored.get('identity') != identity:
        return None
    failed, at = stored.get('failed'), stored.get('at')
    if not isinstance(failed, list) or not isinstance(at, (int, float)):
        return None
    return {'identity': identity, 'failed': failed, 'age': max(0, int(time.time() - at))}


def committed_plugins(cfg, committed):
    """The ``managed.plugins`` block of the last committed generation (status headers carry no managed)."""
    identity = committed.get('identity') if committed else None
    if not identity:
        return None
    stored = storage.read_json(cfg.state / 'manifests' / (identity + '.json'))
    plugins = stored.get('plugins') if isinstance(stored, dict) else None
    try:
        return plugin_sync.check_plugins(plugins) if plugins is not None else None
    except ProtocolError:
        return None


def plugins_status(cfg, committed, windows):
    """Read-only plugin drift against the committed manifest: runs no CLI and never writes state."""
    plugins = committed_plugins(cfg, committed)
    if plugins is None:
        return {'plugins_drift': [], 'plugins_execute': None}
    try:
        plan, _, _, _ = plugin_sync.make_plan(plugins, cfg.home, env=cfg.env, windows=windows, state_dir=cfg.state)
    except Exception as error:  # noqa: BLE001 - status must still answer; an unreadable host counts as drift
        drift = [{'harness': 'all', 'kind': 'step_failed', 'target': 'status', 'detail': type(error).__name__}]
        return {'plugins_drift': drift, 'plugins_execute': plugins['execute']}
    return {'plugins_drift': plugin_sync.pending_drift(plan), 'plugins_execute': plugins['execute']}


def keys_report(cfg, desired):
    """Which allowlisted settings keys an apply would change, and which hook commands it would drop.

    Computed on the same text an apply writes: whole keys replaced first, then the registry entries merged
    in, so a converged host reports nothing and a registry hook is never listed as removed."""
    report = {}
    previous = inventory(cfg)['entries']
    for harness, item in desired.get('settings', {}).items():
        if item['mode'] != 'keys':
            continue
        try:
            source = safefs.read_bytes(cfg.paths[harness]).decode('utf-8')
        except FileNotFoundError:
            source = '{}'
        keys = item['keys']
        commands = set() if 'hooks' in keys else set(previous.get(harness, []))
        base = apply_keys(source, keys)[0]
        after = merge_settings(base, desired['entries'].get(harness, []), commands, harness, windows=os.name == 'nt')[0]
        before_root, after_root = parse_json(source), parse_json(after)
        replaced = [key for key in sorted(keys) if _node_value(before_root, key) != _node_value(after_root, key)]
        removed = sorted(set(hook_commands(_node_value(before_root, 'hooks')))
                         - set(hook_commands(_node_value(after_root, 'hooks')))) if 'hooks' in keys else []
        report[harness] = {'replaced_keys': replaced, 'hooks_removed': removed}
    return report


def _node_value(root, key):
    node = root.get(key)
    return None if node is None else node.value


def plan_report(cfg, desired, operations, merged, pruned):
    """The read-only ``plan`` result: plugin steps with argv, settings keys, and file operations."""
    report = {'settings': keys_report(cfg, desired),
              'files': {'written': sorted(str(item['path']) for item in operations if item['action'] in ('write', 'symlink')),
                        'merged': merged, 'pruned': pruned}}
    plugins = desired.get('plugins')
    if plugins is not None:
        plan, _, _, _ = plugin_sync.make_plan(plugins, cfg.home, env=cfg.env, windows=os.name == 'nt', state_dir=cfg.state)
        report['plugins'] = {'execute': plugins['execute'], 'plan': plugin_sync.summarize(plan, argv=True),
                             'drift': plugin_sync.pending_drift(plan), 'version_ahead': list(plan['version_ahead'])}
    return report


def converge_plugins(header, cfg, result, desired, committed, active, current_generation, windows):
    """Re-run the plugin steps of the already committed manifest: no generation, journal, backups or file writes."""
    digest = header['digest']
    identity = managed_identity(digest, header['managed'])
    if (committed is None or header['generation'] != committed['generation']
            or header['generation'] != current_generation or committed.get('digest') != digest
            or active != digest or committed.get('identity') != identity):
        raise ProtocolError('converge must match the committed generation, digest and identity')
    if desired.get('plugins') is None:
        raise ProtocolError('converge needs a plugins manifest')
    with storage.ApplyLock(cfg.state):
        if (storage.generation(cfg.state) != current_generation
                or storage.read_pointer(cfg.state / 'current', windows=windows) != active):
            raise ProtocolError('state changed while planning; retry')
        if (cfg.state / 'pending.json').exists():
            raise ProtocolError('unfinished transaction; run local recover')
        report = run_plugins(cfg, desired['plugins'], windows)
        record_plugins_attempt(cfg, identity, report)
    result['applied'] = {'written': [], 'merged': [], 'pruned': [], 'plugins': report}


def execute(header, bundle, cfg, result):
    op = header['op']
    if bundle and op in ('status', 'recover'):
        validate_tar(bundle)
    windows = os.name == 'nt'
    # Reject corrupt/symlinked local metadata before following any local pointers.
    for name in ('inventory.json', 'generation', 'pending.json', 'journal.jsonl', 'active', 'last-good', 'staged', 'recovered.json', 'releases', 'manifests', 'backups', ATTEMPT_FILE):
        no_symlink_ancestors(cfg.state / name)
        if safefs.is_symlink(cfg.state / name):
            raise ProtocolError('symlinked receiver metadata')
    old = inventory(cfg)
    current_generation = storage.generation(cfg.state)
    active = storage.read_pointer(cfg.state / 'current', windows=windows)
    last_committed = storage.last_record(cfg.state)
    # `generation` is the reserved high-water mark. The committed fields come from the last journal record, a
    # recover record included, so they always agree with the digest the pointer was reverted to.
    result.update(generation=current_generation, digest=active, **committed_fields(cfg, last_committed, active))
    result.setdefault('applied', {'written': [], 'merged': [], 'pruned': []})
    result['candidates'] = candidates(cfg, set(old['files']) | set(old['symlinks']))
    if op == 'status':
        result['drift'], result['incomplete'], unchecked = drift_scan(cfg, old, active)
        result['drift_complete'], result['drift_unchecked'] = not result['incomplete'], unchecked
        result.update(mcp_status(cfg, active))
        result.update(plugins_status(cfg, last_committed, windows))
        result['plugins_attempt'] = plugins_attempt(cfg, last_committed)
        return
    if op in ('apply', 'rollback') and header['generation'] <= current_generation:
        raise ProtocolError('generation must be strictly increasing')
    if op == 'recover':
        if 'SSH_CONNECTION' in cfg.env or 'SSH_ORIGINAL_COMMAND' in cfg.env:
            raise ProtocolError('recover forbidden over SSH')
        if not cfg.state.exists():
            raise ProtocolError('no local state to recover')
        with storage.ApplyLock(cfg.state):
            leftover = storage.read_json(cfg.state / 'pending.json', None)
            settled = False
            if leftover is not None and leftover.get('id') in storage.journal_ids(cfg.state):
                # A journaled record is committed. Recovery never undoes it; the next run retries the settle.
                if not storage.settle(cfg.state):
                    raise ProtocolError('journaled transaction could not be settled; pending kept')
                settled = True
            recover_releases(cfg.state / 'releases')
            pending_path = cfg.state / 'pending.json'
            pending = storage.read_json(pending_path)
            recovered = storage.read_json(cfg.state / 'recovered.json', {})
            last = storage.last_record(cfg.state)
            # A journaled recover transaction is its own durable marker: nothing left to do.
            done = settled or (pending is None and last is not None and last['op'] == 'recover')
            if not done and (pending is not None or recovered.get('generation') != storage.generation(cfg.state)):
                record = pending if pending is not None else last
                if not record:
                    raise ProtocolError('no transaction to recover')
                if recovered.get('id') == record['id']:
                    safefs.remove_tree(pending_path)
                else:
                    validate_record(cfg, record)
                    if pending is not None:
                        storage.undo_record(cfg.state, record, windows=windows)
                    else:
                        journaled_restore(cfg, record, windows)
            skipped = gc_releases(cfg)
            if skipped:
                result['unexpected_manifest_dirs'] = skipped
            live = storage.last_record(cfg.state)
            pointer = storage.read_pointer(cfg.state / 'current', windows=windows)
            result.update(generation=storage.generation(cfg.state), digest=pointer,
                          **committed_fields(cfg, live, pointer))
        return
    if cfg.state.exists():
        with storage.ApplyLock(cfg.state):
            storage.settle(cfg.state)
    if (cfg.state / 'pending.json').exists():
        raise ProtocolError('unfinished transaction; run local recover')
    members = validate_tar(bundle)
    desired, next_inventory, operations, merged, pruned = build_plan(header['managed'], cfg, members, bundle, old)
    if op == 'plan':
        # Read-only: no lock, no transaction, no generation check; reports what an apply would do.
        result['plan'] = plan_report(cfg, desired, operations, merged, pruned)
        return
    if op == 'converge':
        converge_plugins(header, cfg, result, desired, last_committed, active, current_generation, windows)
        return
    digest = header['digest']
    release = cfg.state / 'releases' / storage.release_name(digest)
    if safefs.is_symlink(release):
        raise ProtocolError('symlinked release')
    # Rollback reuses locally retained content and the original signed managed manifest.
    if op == 'rollback':
        identity = managed_identity(digest, header['managed'])
        manifest = storage.read_json(cfg.state / 'manifests' / (identity + '.json'))
        if manifest is None:
            # Records written before identity keyed manifests used the release name.
            manifest = storage.read_json(cfg.state / 'manifests' / (storage.release_name(digest) + '.json'))
        if not release.is_dir() or manifest != desired:
            raise ProtocolError('rollback release is not retained or manifest differs')
        record = storage.last_record(cfg.state)
        recovered = storage.read_json(cfg.state / 'recovered.json', {})
        if record:
            validate_record(cfg, record)
        # The digest alone is not enough: several retained policies can share one digest.
        if (record and record['before_current'] == digest and record.get('before_identity') == identity
                and recovered.get('id') != record['id']):
            # Restore the actual before-state, including user edits preceding that apply.
            cfg_windows = getattr(cfg, 'windows', windows)
            fresh_merges = merges_by_key(operations, cfg_windows)
            operations, pruned = [], []
            for operation in record['ops']:
                path = Path(operation['path'])
                if cfg.state == path or cfg.state in path.parents:
                    continue
                if operation.get('action') == 'mcp_merge':
                    # Shared live file: put the owned servers back by re-merging, never by overwriting bytes.
                    operations.append(mcp_apply.inverse_op(cfg.state, operation))
                    continue
                fresh_merge = take_merge(fresh_merges, path, cfg_windows)
                before = operation['before']
                if not storage.matches(path, operation['after'], allow_dir=operation.get('action') in ('rmdir', 'mkdir')):
                    if path in (cfg.paths[key] for key in MERGE_HARNESSES):
                        if fresh_merge is not None:
                            operations.append(fresh_merge)
                        continue
                    # A later local edit is snapshotted by the transaction below, then replaced.
                operations.append(restore_operation(cfg, path, before, operation.get('action')))
            operations.extend(fresh_merges.values())
            # Inventory must describe restored ownership, including adopted legacy hooks.
            inv_op = find_op(record['ops'], cfg.state / 'inventory.json', cfg_windows)
            if inv_op and inv_op['before']['kind'] == 'file':
                next_inventory = json.loads(safefs.read_text(cfg.state / inv_op['before']['backup']))
            # Files added under a restored exclusive root since that apply are not in the before-state: remove them.
            restored = set(next_inventory.get('files', [])) | set(next_inventory.get('symlinks', []))
            scheduled = {str(item['path']) for item in operations}
            existing = record.get('exclusive_before') or {}
            for root in next_inventory.get('exclusive', []):
                # The saved inventory is data on disk: revalidate the root and every generated delete before any mutation.
                root_path = cfg.exclusive_root(root)
                if not isinstance(existing.get(root), list):
                    # Unknown before-membership: delete nothing rather than guess.
                    continue
                keep = restored | scheduled | set(existing[root])
                for found in exclusive_extras(root_path, keep, windows=cfg_windows):
                    path = cfg.target(str(found))
                    operations.append({'action': 'delete', 'path': path})
                    pruned.append(str(path))
    # Acquiring creates only state/lock, after all request and plan validation above.
    with storage.ApplyLock(cfg.state):
        if storage.generation(cfg.state) != current_generation or storage.read_pointer(cfg.state / 'current', windows=windows) != active:
            raise ProtocolError('state changed while planning; retry with a new generation')
        if (cfg.state / 'pending.json').exists():
            raise ProtocolError('unfinished transaction; run local recover')
        # Validate/plan again under the lock so cooperating receivers cannot race snapshots.
        if op == 'apply':
            desired, next_inventory, operations, merged, pruned = build_plan(header['managed'], cfg, members, bundle, inventory(cfg))
        cfg.state.chmod(0o700)
        (cfg.state / 'releases').mkdir(exist_ok=True, mode=0o700)
        recover_releases(cfg.state / 'releases')
        identity = managed_identity(digest, header['managed'])
        manifest_op = {'action': 'write', 'path': cfg.state / 'manifests' / (identity + '.json'),
                       'content': json.dumps(desired).encode()}
        # A repair of the active digest must not turn last-good into the active release.
        last_good = active if active != digest else read_digest(cfg.state / 'last-good')
        transaction = storage.Transaction(cfg.state, header,
            operations + metadata_operations(cfg, next_inventory, digest, last_good) + [manifest_op], windows=windows)
        previous = storage.last_record(cfg.state)
        transaction.record['exclusive_before'] = exclusive_membership(inventory(cfg))
        transaction.record['identity'] = identity
        transaction.record['before_identity'] = previous.get('identity') if previous and previous.get('digest') == active else None
        transaction.prepare()
        try:
            storage.atomic_write(cfg.state / 'staged', (digest + '\n').encode())
            # Always extract the signed bundle; a cached release that differs from it is replaced.
            temporary = Path(tempfile.mkdtemp(prefix='.extract-', dir=str(cfg.state / 'releases')))
            try:
                extract_tar(bundle, temporary, members)
                if not release.exists():
                    fsretry.replace(temporary, release)
                elif not trees_equal(release, temporary):
                    replace_release(release, temporary, cfg.state / 'releases')
            finally:
                if temporary.exists():
                    fsretry.rmtree(temporary)
            transaction.apply()
        except Exception:
            # A journaled record may not be durable yet (the directory fsync can fail after the
            # rename became visible): keep pending.json so the next run settles it after an fsync.
            journaled = transaction.record['id'] in storage.journal_ids(cfg.state)
            if not journaled and (cfg.state / 'pending.json').exists():
                storage.undo_record(cfg.state, transaction.record, windows=windows)
            raise
        gc_releases(cfg)
        result['applied'] = {'written': [str(item['path']) for item in operations if item['action'] in ('write', 'symlink')],
                             'merged': merged, 'pruned': pruned}
        result.update(generation=header['generation'], digest=digest,
                      **committed_fields(cfg, transaction.record, storage.read_pointer(cfg.state / 'current', windows=windows)))
        result['candidates'] = candidates(cfg, set(next_inventory['files']) | set(next_inventory['symlinks']))
        # CLI steps run after the file commit, still under the lock but outside the transaction (it cannot
        # undo them); a rollback runs them too, converging plugins on the restored generation's manifest.
        if desired.get('plugins') is not None:
            result['applied']['plugins'] = run_plugins(cfg, desired['plugins'], windows)
            record_plugins_attempt(cfg, identity, result['applied']['plugins'])
