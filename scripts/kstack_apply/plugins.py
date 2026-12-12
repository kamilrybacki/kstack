"""Hub-authoritative plugin sync: validate the manifest, diff it against the host, run fixed argv steps.

Every command line is built from fixed templates whose variable parts (plugin ids, marketplace names,
repos, semver, npm names) were validated against strict patterns, and runs with ``shell=False``.
Plugin option values, plugin data directories and ``installPath`` are never read or reported.
"""
from __future__ import annotations

import copy
import json
import ntpath
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .protocol import ProtocolError, child_env

try:  # Python 3.11+; the receiver floor is 3.10
    import tomllib
except ImportError:  # pragma: no cover - exercised through the fallback parser test
    tomllib = None

STATE_FILE = 'plugins.json'
_NAME = re.compile(r'[a-z0-9][a-z0-9._-]*')
_REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9._-]*')
_SEMVER = re.compile(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.-]*)?(?:\+[0-9A-Za-z][0-9A-Za-z.-]*)?')
_SHA = re.compile(r'[0-9a-f]{40}')
_SHA_PREFIX = re.compile(r'[0-9a-f]{7,40}')
_CMD_META = re.compile(r'[%^&|<>"\x00-\x1f]')
_HARNESSES = ('claude', 'codex')


def valid_name(value) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def valid_plugin_id(value) -> bool:
    if not isinstance(value, str) or value.count('@') != 1:
        return False
    plugin, market = value.split('@')
    return valid_name(plugin) and valid_name(market)


def valid_repo(value) -> bool:
    return isinstance(value, str) and _REPO.fullmatch(value) is not None


def valid_semver(value) -> bool:
    return isinstance(value, str) and _SEMVER.fullmatch(value) is not None


def valid_plugin_version(value) -> bool:
    """A plugin version is semver, or a commit-sha prefix when the plugin ships no semver."""
    if not isinstance(value, str):
        return False
    return valid_semver(value) or _SHA_PREFIX.fullmatch(value) is not None


def valid_sha(value) -> bool:
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def _object(value, keys, what):
    if not isinstance(value, dict) or set(value) - set(keys):
        raise ProtocolError(f'invalid {what}')
    return value


def _check_marketplaces(value, what):
    if not isinstance(value, dict):
        raise ProtocolError(f'invalid {what} marketplaces')
    result = {}
    for name, entry in value.items():
        if not valid_name(name):
            raise ProtocolError(f'invalid {what} marketplace name')
        _object(entry, ('repo', 'implicit', 'unmanaged'), f'{what} marketplace')
        if entry.get('unmanaged') is True and set(entry) == {'unmanaged'} and what == 'codex':
            result[name] = {'unmanaged': True}
        elif entry.get('implicit') is True and set(entry) == {'implicit'}:
            result[name] = {'implicit': True}
        elif set(entry) == {'repo'} and valid_repo(entry.get('repo')):
            result[name] = {'repo': entry['repo']}
        else:
            raise ProtocolError(f'invalid {what} marketplace source')
    return result


def _check_harness(value, what):
    _object(value, ('marketplaces', 'plugins'), what)
    markets = _check_marketplaces(value.get('marketplaces', {}), what)
    plugin_map = value.get('plugins', {})
    if not isinstance(plugin_map, dict):
        raise ProtocolError(f'invalid {what} plugins')
    result = {}
    for plugin_id, entry in plugin_map.items():
        market = plugin_id.split('@')[1] if valid_plugin_id(plugin_id) else None
        if market not in markets or markets[market].get('unmanaged'):
            raise ProtocolError(f'invalid {what} plugin id')
        if what == 'claude':
            _object(entry, ('enabled', 'version', 'sha'), 'claude plugin')
            if (type(entry.get('enabled')) is not bool or not valid_plugin_version(entry.get('version'))
                    or not (entry.get('sha') == '' or valid_sha(entry.get('sha')))):
                raise ProtocolError('invalid claude plugin entry')
            result[plugin_id] = {'enabled': entry['enabled'], 'version': entry['version'], 'sha': entry['sha']}
        else:
            _object(entry, ('enabled',), 'codex plugin')
            if entry.get('enabled') is not True:
                raise ProtocolError('invalid codex plugin entry')
            result[plugin_id] = {'enabled': True}
    return {'marketplaces': markets, 'plugins': result}


def _check_npm(value):
    if not isinstance(value, dict):
        raise ProtocolError('invalid npm section')
    result = {}
    for name, entry in value.items():
        _object(entry, ('version', 'bin'), 'npm package')
        bins = entry.get('bin', [])
        if (not valid_name(name) or not valid_semver(entry.get('version'))
                or not isinstance(bins, list) or not all(valid_name(item) for item in bins)):
            raise ProtocolError('invalid npm package')
        result[name] = {'version': entry['version'], 'bin': list(bins)}
    return result


def check_plugins(value):
    """Validate ``managed.plugins`` and return a normalised copy."""
    if not isinstance(value, dict) or set(value) != {'manifest', 'execute'} or type(value['execute']) is not bool:
        raise ProtocolError('invalid plugins block')
    manifest = _object(value['manifest'], ('version', 'claude', 'codex', 'npm'), 'plugin manifest')
    if type(manifest.get('version')) is not int or manifest['version'] != 1:
        raise ProtocolError('unsupported plugin manifest version')
    result = {'version': 1}
    for harness in _HARNESSES:
        if harness in manifest:
            result[harness] = _check_harness(manifest[harness], harness)
    if 'npm' in manifest:
        result['npm'] = _check_npm(manifest['npm'])
    return {'manifest': result, 'execute': value['execute']}


def npm_prefix(home, *, windows, environ=None):
    if not windows:
        return posixpath.join(str(home), '.local')
    environ = os.environ if environ is None else environ
    appdata = environ.get('APPDATA') or ''
    if (not ntpath.isabs(appdata) or not ntpath.splitdrive(appdata)[0] or _CMD_META.search(appdata)):
        raise ProtocolError('APPDATA is required to locate the npm prefix')
    return ntpath.join(appdata, 'npm')


def check_argv(argv, *, windows):
    """Defence in depth: .cmd shims go through cmd.exe, so its metacharacters never reach an argument."""
    for arg in argv:
        if not isinstance(arg, str) or '\x00' in arg or '\n' in arg or '\r' in arg:
            raise ProtocolError('invalid command argument')
        if windows and _CMD_META.search(arg):
            raise ProtocolError('unsafe command argument')


# --- plan -----------------------------------------------------------------------------------

def _version_key(version):
    core, _, rest = version.partition('+')
    core, _, pre = core.partition('-')
    numbers = tuple(int(part) for part in core.split('.'))
    return numbers, (1, ()) if not pre else (0, tuple(
        (0, int(p), '') if p.isdigit() else (1, 0, p) for p in pre.split('.')))


def _step(harness, action, target, argv, data=False):
    return {'harness': harness, 'action': action, 'target': target, 'argv': list(argv), 'data': data}


def _claude_plugin_steps(plugin_id, want, have, state):
    """Returns (steps, version_ahead, differs): ``differs`` marks a plugin an update could not bring to the
    manifest version (it is converged as latest, so no update step is planned until the manifest changes)."""
    base = ['claude', 'plugin']
    steps = []
    enabled = have['enabled'] if have else None
    differs = False
    if have is None:
        steps.append(_step('claude', 'install', plugin_id, base + ['install', plugin_id, '--scope', 'user']))
        enabled = True
    else:
        if valid_semver(want['version']) and valid_semver(have['version']):
            want_key, have_key = _version_key(want['version']), _version_key(have['version'])
            if have_key > want_key:
                return _flip(steps, plugin_id, want, enabled), True, False
            stale = have_key < want_key
        else:
            # commit-sha versions carry no ordering: any difference is stale
            stale = have['version'] != want['version']
        if not stale and want['sha'] and not _sha_matches(want['sha'], have['sha']):
            stale = True
        if stale:
            if _converged_as_latest(state, plugin_id, want, have):
                differs = True
            else:
                steps.append(_step('claude', 'update', plugin_id, base + ['update', plugin_id, '-y']))
    return _flip(steps, plugin_id, want, enabled), False, differs


_SYNTHETIC_SHA = re.compile(r'[0-9a-f]{12}0{8}[0-9a-f]{20}')


def _sha_matches(want_sha, have_sha):
    """Exact match, except Claude Code's synthetic shas ('<12-hex version>00000000<suffix>', written for
    git-subdir marketplace plugins): their suffix is host-specific, so only the version prefix is compared."""
    if want_sha == have_sha:
        return True
    both_synthetic = all(isinstance(s, str) and _SYNTHETIC_SHA.fullmatch(s) for s in (want_sha, have_sha))
    return bool(both_synthetic) and want_sha[:12] == have_sha[:12]


def _converged_as_latest(state, plugin_id, want, have):
    """True when an update already ran for exactly this manifest want and left exactly this live version."""
    record = state.get('converged', {}).get(plugin_id)
    return (isinstance(record, dict)
            and record.get('expected') == {'version': want['version'], 'sha': want['sha']}
            and record.get('live') == {'version': have['version'], 'sha': have['sha']})


def _flip(steps, plugin_id, want, enabled):
    if enabled != want['enabled']:
        verb = 'enable' if want['enabled'] else 'disable'
        steps.append(_step('claude', verb, plugin_id, ['claude', 'plugin', verb, plugin_id, '--scope', 'user']))
    return steps


def build_plan(desired, live, state, *, prefix):
    """Diff the desired plugins against live host state; pure and side-effect free."""
    manifest = desired['manifest']
    markets_add, installs, removals, market_removals, npm_steps = [], [], [], [], []
    drift, ahead, info = [], [], []
    for harness in _HARNESSES:
        section = manifest.get(harness)
        if section is None:
            continue
        host = live[harness]
        if not host['cli']:
            drift.append({'harness': harness, 'kind': 'cli_missing', 'target': ''})
            continue
        unmanaged = {name for name, entry in section['marketplaces'].items() if entry.get('unmanaged')}
        for name, entry in section['marketplaces'].items():
            if 'repo' in entry and name not in host['marketplaces']:
                markets_add.append(_step(harness, 'marketplace-add', name,
                                         [harness, 'plugin', 'marketplace', 'add', entry['repo']]))
        for plugin_id in sorted(section['plugins']):
            want, have = section['plugins'][plugin_id], host['plugins'].get(plugin_id)
            if harness == 'claude':
                steps, is_ahead, differs = _claude_plugin_steps(plugin_id, want, have, state)
                installs.extend(steps)
                if is_ahead:
                    ahead.append(plugin_id)
                if differs:
                    info.append({'harness': harness, 'kind': 'version_differs', 'target': plugin_id})
            elif have is None:
                installs.append(_step('codex', 'add', plugin_id, ['codex', 'plugin', 'add', plugin_id]))
        for plugin_id in sorted(set(host['plugins']) - set(section['plugins'])):
            if plugin_id.split('@')[-1] in unmanaged:
                continue
            argv = ([harness, 'plugin', 'uninstall', plugin_id, '--scope', 'user', '--keep-data'] if harness == 'claude'
                    else [harness, 'plugin', 'remove', plugin_id])
            removals.append(_step(harness, 'uninstall' if harness == 'claude' else 'remove', plugin_id, argv, True))
        for name, entry in sorted(host['marketplaces'].items()):
            declared = section['marketplaces'].get(name)
            if declared is None and not entry.get('implicit'):
                market_removals.append(_step(harness, 'marketplace-remove', name,
                                             [harness, 'plugin', 'marketplace', 'remove', name]))
    npm = manifest.get('npm')
    if npm is not None:
        host = live['npm']
        if not host['available']:
            drift.append({'harness': 'npm', 'kind': 'node_missing', 'target': ''})
        else:
            for name in sorted(npm):
                if host['installed'].get(name) != npm[name]['version']:
                    npm_steps.append(_step('npm', 'install', name, [
                        'npm', 'install', '-g', '--prefix', prefix, f"{name}@{npm[name]['version']}"]))
            for name in sorted(set(state.get('npm', {})) - set(npm)):
                if name in host['installed'] and valid_name(name):
                    npm_steps.append(_step('npm', 'uninstall', name, ['npm', 'uninstall', '-g', '--prefix', prefix, name]))
    return {'steps': markets_add + installs + removals + market_removals + npm_steps,
            'drift': drift, 'version_ahead': ahead, 'info': info}


INFO_KINDS = ('version_differs',)


def blocking_drift(drift):
    """Drift that needs action; info-only kinds (a version that differs but needs no step) are left out."""
    return [item for item in drift if item.get('kind') not in INFO_KINDS]


def pending_drift(plan):
    return list(plan['drift']) + list(plan.get('info', [])) + [
        {'harness': step['harness'], 'kind': 'pending_step', 'target': step['target'], 'action': step['action']}
        for step in plan['steps']]


def final_drift(plan, results):
    failures = [{'harness': r['harness'], 'kind': r.get('kind', 'step_failed'), 'target': r['target']}
                for r in results if not r['ok']]
    return list(plan['drift']) + list(plan.get('info', [])) + failures


# --- runner ---------------------------------------------------------------------------------

def resolve_executable(name, *, which):
    """Resolve the CLI on PATH; on Windows ``which`` honours PATHEXT, so npm's ``.cmd`` shims are found."""
    return which(name)


def _default_which(env):
    return lambda name: shutil.which(name, path=env.get('PATH'))


def execute_plan(plan, *, env, timeout, windows=False, which=None, run=subprocess.run, budget=None,
                 clock=time.monotonic):
    """Run each step in order; a failing step never aborts the rest. Output is not retained.

    ``budget`` caps the whole run in seconds: each step gets at most the time left, and once it is
    spent the remaining steps are reported as failed without running, so they stay drift."""
    which = which or _default_which(env)
    child = child_env(env)
    started = clock()
    results = []
    for step in plan['steps']:
        outcome = {'harness': step['harness'], 'action': step['action'], 'target': step['target'], 'ok': False}
        argv = list(step['argv'])
        step_limit = timeout
        if budget is not None:
            remaining = budget - (clock() - started)
            if remaining <= 0:
                outcome['kind'] = 'step_failed'
                results.append(outcome)
                continue
            step_limit = min(timeout, remaining)
        try:
            exe = resolve_executable(argv[0], which=which)
            if exe is None:
                outcome['kind'] = 'cli_missing'
            else:
                argv = [exe] + argv[1:]
                check_argv(argv, windows=windows)
                done = run(argv, shell=False, env=child, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=step_limit)
                outcome['ok'] = done.returncode == 0
                if not outcome['ok']:
                    outcome['kind'] = 'step_failed'
        except subprocess.TimeoutExpired:
            outcome['kind'] = 'step_failed'
        except (OSError, ProtocolError):
            outcome['kind'] = 'step_failed'
        results.append(outcome)
    return results


# --- live state -----------------------------------------------------------------------------

def _load_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def parse_codex_plugins_fallback(text):
    """Minimal ``[plugins."id"]`` + ``enabled = bool`` reader for Pythons without tomllib."""
    result, current = {}, None
    for raw in text.splitlines():
        line = raw.split('#', 1)[0].strip()
        header = re.fullmatch(r'\[plugins\.(?:"([^"]+)"|([A-Za-z0-9_-]+))\]', line)
        if header:
            current = header.group(1) or header.group(2)
            continue
        if line.startswith('['):
            current = None
        elif current is not None:
            match = re.fullmatch(r'enabled\s*=\s*(true|false)', line)
            if match:
                result[current] = match.group(1) == 'true'
    return result


def _read_codex_plugins(path):
    try:
        text = Path(path).read_text(encoding='utf-8')
    except OSError:
        return {}
    if tomllib is not None:
        try:
            table = tomllib.loads(text).get('plugins', {})
        except ValueError:
            return {}
        flags = {key: value.get('enabled') for key, value in table.items() if isinstance(value, dict)}
    else:
        flags = parse_codex_plugins_fallback(text)
    return {key: {'enabled': True} for key, flag in flags.items() if flag is True and valid_plugin_id(key)}


def _read_claude(home):
    root = Path(home) / '.claude'
    installed = (_load_json(root / 'plugins/installed_plugins.json') or {}).get('plugins')
    enabled = (_load_json(root / 'settings.json') or {}).get('enabledPlugins')
    enabled = enabled if isinstance(enabled, dict) else {}
    plugin_map = {}
    for plugin_id, entries in (installed if isinstance(installed, dict) else {}).items():
        user = [e for e in entries if isinstance(e, dict) and e.get('scope') == 'user'] if isinstance(entries, list) else []
        if not valid_plugin_id(plugin_id) or not user:
            continue
        version, sha = user[0].get('version'), user[0].get('gitCommitSha')
        plugin_map[plugin_id] = {'enabled': enabled.get(plugin_id) is True,
                                 'version': version if isinstance(version, str) else '',
                                 'sha': sha if isinstance(sha, str) else ''}
    markets = {}
    for name, entry in (_load_json(root / 'plugins/known_marketplaces.json') or {}).items():
        source = entry.get('source') if isinstance(entry, dict) else None
        if valid_name(name) and isinstance(source, dict) and source.get('source') == 'github':
            markets[name] = {'repo': source['repo'] if valid_repo(source.get('repo')) else ''}
    return plugin_map, markets


def _read_npm(prefix, windows):
    base = Path(prefix) / ('node_modules' if windows else 'lib/node_modules')
    installed = {}
    try:
        names = sorted(item.name for item in base.iterdir())
    except OSError:
        return installed
    for name in names:
        package = _load_json(base / name / 'package.json')
        if package and valid_name(name) and isinstance(package.get('version'), str):
            installed[name] = package['version']
    return installed


def read_live(home, *, windows, which, prefix):
    plugin_map, markets = _read_claude(home)
    return {
        'claude': {'cli': which('claude') is not None, 'marketplaces': markets, 'plugins': plugin_map},
        'codex': {'cli': which('codex') is not None, 'marketplaces': {},
                  'plugins': _read_codex_plugins(Path(home) / '.codex/config.toml')},
        'npm': {'available': which('npm') is not None and which('node') is not None,
                'installed': _read_npm(prefix, windows)},
    }


# --- receiver state -------------------------------------------------------------------------

def load_state(state_dir):
    value = _load_json(Path(state_dir) / STATE_FILE)
    return value if value is not None else {}


def save_state(state_dir, state):
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix='.plugins-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(state, handle, sort_keys=True, separators=(',', ':'))
        os.replace(tmp, directory / STATE_FILE)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def update_state(state, desired, plan, results, live_after):
    """Record what this receiver installed (npm) and which updates converged; returns a new dict."""
    new = copy.deepcopy(state)
    npm_state = new.setdefault('npm', {})
    manifest = desired['manifest']
    ok = {(r['harness'], r['action'], r['target']) for r in results if r['ok']}
    for step in plan['steps']:
        key = (step['harness'], step['action'], step['target'])
        if key not in ok:
            continue
        if step['harness'] == 'npm' and step['action'] == 'install':
            npm_state[step['target']] = manifest['npm'][step['target']]['version']
        elif step['harness'] == 'npm' and step['action'] == 'uninstall':
            npm_state.pop(step['target'], None)
    wanted = manifest.get('claude', {}).get('plugins', {})
    converged = {k: v for k, v in new.get('converged', {}).items() if k in wanted}
    for step in plan['steps']:
        key = (step['harness'], step['action'], step['target'])
        if step['harness'] != 'claude' or step['action'] != 'update' or key not in ok:
            continue
        want, have = wanted[step['target']], live_after['claude']['plugins'].get(step['target'])
        if have and (have['version'] != want['version'] or (want['sha'] and not _sha_matches(want['sha'], have['sha']))):
            converged[step['target']] = {'expected': {'version': want['version'], 'sha': want['sha']},
                                         'live': {'version': have['version'], 'sha': have['sha']}}
    if converged:
        new['converged'] = converged
    else:
        new.pop('converged', None)
    return new


# --- orchestration --------------------------------------------------------------------------

STEP_TIMEOUT = 300


def step_timeout(env) -> int:
    """Per-step timeout; ``KSTACK_APPLY_PLUGIN_TIMEOUT`` overrides it within 1..3600 seconds."""
    raw = env.get('KSTACK_APPLY_PLUGIN_TIMEOUT')
    if raw is not None and raw.isdigit() and 1 <= int(raw) <= 3600:
        return int(raw)
    return STEP_TIMEOUT


# Total time one plugin run may take. The hub's SSH timeout for a plugin-carrying push
# (kstack_hub.push.DEFAULT_PLUGINS_TIMEOUT) must stay above it.
TOTAL_BUDGET = 600


def plugin_budget(env) -> int:
    """Total plugin run budget; ``KSTACK_APPLY_PLUGIN_BUDGET`` overrides it within 1..7200 seconds."""
    raw = env.get('KSTACK_APPLY_PLUGIN_BUDGET')
    if raw is not None and raw.isdigit() and 1 <= int(raw) <= 7200:
        return int(raw)
    return TOTAL_BUDGET


def tool_env(env, home, *, prefix, windows):
    """Copy of ``env`` whose PATH also holds the user tool dirs; sshd forced commands get a minimal PATH.

    An absolute ``KSTACK_NODE_DIR`` is moved to the front, so its node and npm are used."""
    join = ntpath.join if windows else posixpath.join
    extra = [prefix if windows else join(prefix, 'bin')]
    if not windows:
        extra.insert(0, join(str(home), '.local', 'bin'))
    separator = ';' if windows else ':'
    current = [part for part in env.get('PATH', '').split(separator) if part]
    node_dir = (env.get('KSTACK_NODE_DIR') or '').strip()
    absolute = ntpath.isabs(node_dir) if windows else posixpath.isabs(node_dir)
    if node_dir and absolute:
        # A host-chosen Node install wins over PATH shims (e.g. ones sshd cannot run).
        current = [node_dir] + [part for part in current if part != node_dir]
    merged = list(current)
    for part in extra:
        if part not in merged:
            merged.append(part)
    new = dict(env)
    new['PATH'] = separator.join(merged)
    return new


def make_plan(desired, home, *, env, windows, which=None, state_dir):
    """Diff ``desired`` against the host without running anything; returns ``(plan, tool environment, live state, npm prefix)``."""
    prefix = npm_prefix(str(home), windows=windows, environ=env)
    tools = tool_env(env, home, prefix=prefix, windows=windows)
    which = which or _default_which(tools)
    live = read_live(home, windows=windows, which=which, prefix=prefix)
    return build_plan(desired, live, load_state(state_dir), prefix=prefix), tools, live, prefix


def summarize(plan, *, argv=False):
    keys = ('harness', 'action', 'target') + (('argv',) if argv else ())
    return [{key: step[key] for key in keys} for step in plan['steps']]


def reconcile(desired, home, state_dir, *, env, windows, run=subprocess.run, which=None):
    """Plan, then (when ``desired['execute']``) run the steps; returns a report free of command output."""
    plan, tools, live, prefix = make_plan(desired, home, env=env, windows=windows, which=which, state_dir=state_dir)
    report = {'execute': desired['execute'], 'plan': summarize(plan), 'results': [],
              'drift': [], 'version_ahead': list(plan['version_ahead'])}
    if desired['execute'] and plan['steps']:
        results = execute_plan(plan, env=tools, timeout=step_timeout(env), windows=windows,
                               which=which or _default_which(tools), run=run, budget=plugin_budget(env))
        after = read_live(home, windows=windows, which=which or _default_which(tools), prefix=prefix)
        state = load_state(state_dir)
        new_state = update_state(state, desired, plan, results, after)
        if new_state != state:
            save_state(state_dir, new_state)
        report['results'] = results
        report['drift'] = final_drift(plan, results)
    else:
        report['drift'] = pending_drift(plan) if not desired['execute'] else list(plan['drift']) + list(plan['info'])
    return report
