"""One-shot reconcile: bring every enabled subscription to the bundle rendered from the repo.

Per host: signed status preflight, render, in_sync check, then allocate a fresh generation, sign,
push and record. A generation is never resent: every push attempt allocates a new one, floored at
the host's reported high-water mark. A lost or unreadable reply is resolved by a status probe.
"""
from datetime import datetime, timezone

from .bundle import MCP_FEATURE, build_bundle, envelope
from .hooks import UPGRADE_NOTE
from .mcp import mcp_lists
from .inventory import profile_for
from .push import DEFAULT_TIMEOUT, classify, classify_transport, push
from .sign import sign
from . import HubError
from .store import ERROR_CODE, MAX_DRIFT

OK_STATUSES = ('applied', 'in_sync')
# An offline host stays healthy until its last contact is older than ctx['offline_after'] seconds.
HEALTHY_STATUSES = OK_STATUSES + ('offline',)
DEFAULT_OFFLINE_AFTER = 7 * 24 * 3600
# After a plugin step failed, the same bundle is not pushed again until this many seconds have passed.
DEFAULT_PLUGINS_BACKOFF = 6 * 3600


class HostError(HubError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class HostOffline(HostError):
    """The host could not be reached at the network level (not an auth or host-key failure)."""


def _signed(bundle, signing_key):
    return envelope(bundle, sign(bundle.raw, signing_key))


def _status(ctx, host_id, entry, profile):
    bundle = build_bundle(ctx['repo'], profile, 0, ctx['issued_at'], 'status')
    return push(entry, _signed(bundle, ctx['signing_key']), ctx['ssh_key'], env=ctx['env'], timeout=ctx['timeout'])


def _valid_status(result, host_id):
    reply = result.reply
    return (reply is not None and reply['ok'] is True and reply.get('host') == host_id
            and type(reply.get('generation')) is int and reply['generation'] >= 0)


def _preflight(ctx, store, host_id, entry, profile):
    result = _status(ctx, host_id, entry, profile)
    if not _valid_status(result, host_id):
        message = f'preflight failed ({result.transport or "invalid reply"})'
        if result.reply is None and classify_transport(result) == 'offline':
            raise HostOffline('offline', message)
        # Any other failure is still an attempt: first_seen starts the offline clock here, so a host
        # that first fails on auth or a signature does not get a fresh grace period later.
        if result.reply is not None and result.reply['ok'] is False:
            code, message = 'preflight_rejected', _error_message(result.reply)
        else:
            code = 'unreachable'
        raise HostError(code, message if store is None else _note_attempt(store, host_id, message))
    if store is not None:  # the read-only plan op passes no store: it must leave no trace
        store.record_contact(host_id, reached=True)
    home = (result.reply.get('preflight') or {}).get('home')
    if home != entry['home']:
        raise HostError('home_mismatch', 'the host reports a different home than the inventory')
    return result.reply


def _note_attempt(store, host_id, message):
    """Record a failed attempt; written only until first_seen is set, so a failing host costs no
    store write per cycle. last_contact is left alone: it moves only on success. A store failure
    here is folded into the host's own error message instead of replacing it."""
    try:
        state = store.get(host_id)
        if state is None or state.get('first_seen') is None:
            store.record_contact(host_id, reached=False)
    except (HubError, OSError, ValueError) as err:
        return f'{message}; recording contact failed ({type(err).__name__})'[:500]
    return message


def _drift(reply):
    drift = reply.get('drift')
    if not isinstance(drift, list):
        return []
    return [path for path in drift if isinstance(path, str) and path][:MAX_DRIFT]


def _plugins_drift(reply):
    drift = reply.get('plugins_drift')
    if not isinstance(drift, list):
        return []
    items = []
    for item in drift:
        if isinstance(item, dict) and isinstance(item.get('harness'), str) and isinstance(item.get('kind'), str):
            items.append({key: str(item[key])[:200] for key in ('harness', 'kind', 'target', 'action', 'detail')
                          if isinstance(item.get(key), str)})
    return items[:MAX_DRIFT]


INFO_PLUGIN_KINDS = ('version_differs',)


def _blocking(plugin_drift):
    """Plugin drift that keeps a host out of sync; info kinds (a pinned-latest version) are only reported."""
    return [item for item in plugin_drift if item['kind'] not in INFO_PLUGIN_KINDS]


def _post_apply_plugins(reply, fallback):
    """The plugin drift the receiver measured after its run (`applied.plugins.drift`), else ``fallback``."""
    applied = reply.get('applied') if isinstance(reply, dict) else None
    plugins = applied.get('plugins') if isinstance(applied, dict) else None
    if not isinstance(plugins, dict) or not isinstance(plugins.get('drift'), list):
        return fallback, False
    return _plugins_drift({'plugins_drift': plugins['drift']}), True


def _with_drift(outcome, drift, plugins_drift=None):
    outcome = {**outcome, 'drift': drift} if drift else outcome
    return {**outcome, 'plugins_drift': plugins_drift} if plugins_drift else outcome


def _error_message(reply):
    error = reply.get('error') if isinstance(reply.get('error'), dict) else {}
    return str(error.get('message', 'rejected'))[:500]


def _error_code(reply):
    error = reply.get('error') if isinstance(reply.get('error'), dict) else {}
    code = error.get('code')
    return code if isinstance(code, str) and ERROR_CODE.fullmatch(code) else 'rejected'


def _features(reply):
    """What the receiver advertised in its preflight; an older receiver advertises nothing."""
    found = ((reply or {}).get('preflight') or {}).get('features')
    return [item for item in found if isinstance(item, str)] if isinstance(found, list) else []


def reconcile_host(ctx, store, host_id, entry, harnesses, plugins=False):
    profile = profile_for(host_id, entry, harnesses)
    # Read and validate the MCP source before anything is sent, so a malformed source fails the host
    # up front instead of after the receiver has already applied.
    servers = mcp_lists(ctx['repo'], profile['harnesses'])
    pre = _preflight(ctx, store, host_id, entry, profile)
    features = _features(pre)
    # managed.mcp only goes to a receiver that advertises mcp-v1 (an older one would reject the unknown
    # key and refuse every push). The same features feed every bundle of this run, so identities stay comparable.
    outcome = _reconcile_with(ctx, store, host_id, entry, profile, pre, plugins, features)
    notes = _upgrade_notes(servers, features)
    if notes:
        outcome = {**outcome, 'notes': [*outcome.get('notes', []), *notes]}
    elif servers:
        # The servers this host was sent, so a run's output shows what the receiver now holds.
        outcome = {**outcome, 'mcp': _server_names(servers)}
    return outcome


def _upgrade_notes(servers, features):
    """The hub has MCP servers for this host but the receiver cannot take them: one place for reconcile and plan."""
    return [UPGRADE_NOTE] if servers and MCP_FEATURE not in features else []


def _server_names(servers):
    return {harness: [item['name'] for item in items] for harness, items in servers.items()}


def _reconcile_with(ctx, store, host_id, entry, profile, pre, plugins, features):
    rendered = build_bundle(ctx['repo'], profile, 1, ctx['issued_at'], plugins=plugins, features=features).summary
    digest, fingerprint = rendered['digest'], rendered['fingerprint']
    identity = rendered['identity']
    state = store.get(host_id)
    target = state['target']
    # Catch up a push whose result was never recorded (the hub stopped after the host applied it).
    if (target and target['generation'] == pre.get('committed_generation') and target['digest'] == pre.get('committed_digest')
            and target.get('identity') is not None and target.get('identity') == pre.get('committed_identity')
            and (state['applied'] or {}).get('generation') != target['generation']):
        store.record_result(host_id, target['generation'], {'status': 'applied', 'digest': target['digest']})
        state = store.get(host_id)
    applied = state['applied']
    drift = _drift(pre)
    plugin_drift = _plugins_drift(pre)
    # Plugin drift only gates sync when the subscription lets the receiver act on it; otherwise it is
    # reported and never causes a push (a push could not fix it).
    blocking_plugin_drift = _blocking(plugin_drift) if plugins else []
    files_in_sync = bool(applied and applied['digest'] == digest and applied.get('fingerprint') == fingerprint
                         and pre.get('committed_digest') == digest
                         and pre.get('committed_generation') == applied['generation']
                         and pre.get('committed_identity') == identity and not drift and not pre.get('incomplete'))
    if files_in_sync and not blocking_plugin_drift:
        return _with_drift({'status': 'in_sync', 'generation': applied['generation'], 'digest': digest,
                            'fingerprint': fingerprint}, [], plugin_drift)
    if files_in_sync:
        return _converge_plugins(ctx, host_id, entry, profile, pre, applied, (digest, fingerprint, identity),
                                 plugin_drift, blocking_plugin_drift, features)
    override = state['subscription'].get('override_digest')
    if override and override != digest:
        raise HostError('pinned', 'an override digest pins this host to a different bundle')
    if drift:
        store.record_drift(host_id, drift)
    generation = store.allocate(host_id, digest, ctx['source_sha'], 'apply', ctx['issued_at'],
                                minimum=pre['generation'], identity=identity)
    bundle = build_bundle(ctx['repo'], profile, generation, ctx['issued_at'], plugins=plugins, features=features)
    # A bundle that carries plugin steps gets the longer timeout; the status calls keep the short one.
    result = push(entry, _signed(bundle, ctx['signing_key']), ctx['ssh_key'], env=ctx['env'],
                  timeout=plugin_timeout(ctx) if plugins else ctx['timeout'])
    verdict = classify(result, host_id, generation, digest)
    if verdict == 'applied':
        store.record_result(host_id, generation, {'status': 'applied', 'digest': digest, 'fingerprint': fingerprint})
        after, measured = _post_apply_plugins(result.reply, plugin_drift)
        failed = plugins and measured and _blocking(after)
        return _with_drift({'status': 'plugins_failed' if failed else 'applied', 'generation': generation,
                            'digest': digest, 'fingerprint': fingerprint}, drift, after)
    if verdict == 'rejected':
        code = _error_code(result.reply)
        return _fail(store, host_id, generation, digest, 'rejected', code, _error_message(result.reply), drift, plugin_drift)
    probe = _status(ctx, host_id, entry, profile)
    if _valid_status(probe, host_id):
        if (probe.reply.get('committed_generation') == generation and probe.reply.get('committed_digest') == digest
                and probe.reply.get('committed_identity') == identity):
            store.record_result(host_id, generation, {'status': 'applied', 'digest': digest, 'fingerprint': fingerprint})
            # The reply was lost (a timeout, say): the files landed, but plugin steps may be unfinished.
            # What the receiver measures now decides; a timeout is never reported as applied over that.
            probed = _plugins_drift(probe.reply)
            incomplete = plugins and _blocking(probed)
            return _with_drift({'status': 'plugins_failed' if incomplete else 'applied', 'generation': generation,
                                'digest': digest, 'fingerprint': fingerprint}, drift, probed if plugins else plugin_drift)
        message = f'push outcome {result.transport or "unclear"}; the host did not apply it'
        return _fail(store, host_id, generation, digest, 'rejected', 'not_applied', message, drift, plugin_drift)
    message = f'push outcome {result.transport or "unclear"}; status probe failed'
    return _fail(store, host_id, generation, digest, 'unknown', 'unknown', message, drift, plugin_drift)


def plugin_timeout(ctx):
    """SSH timeout for a push that carries plugin steps; it must outlast the receiver's plugin time budget."""
    return ctx.get('plugins_timeout') or ctx['timeout']


def _attempt_blocks(attempt, identity, blocking, backoff):
    """True when the host already failed these plugin steps for this manifest and the backoff has not run out."""
    if not isinstance(attempt, dict) or attempt.get('identity') != identity:
        return False
    age, failed = attempt.get('age'), attempt.get('failed')
    if type(age) is not int or not isinstance(failed, list) or age >= backoff:
        return False
    known = {(item.get('harness'), item.get('target')) for item in failed if isinstance(item, dict)}
    return all((item.get('harness'), item.get('target')) in known for item in blocking)


def _converge_plugins(ctx, host_id, entry, profile, pre, applied, rendered, plugin_drift, blocking, features=None):
    """Files are in sync and only plugin drift is left: retry the plugin steps without a new generation.

    A host that already failed the same steps for this bundle is left alone until the backoff expires or the
    bundle changes, so a missing CLI cannot rotate the file backups out. No store write: nothing was applied."""
    digest, fingerprint, identity = rendered
    base = {'generation': applied['generation'], 'digest': digest, 'fingerprint': fingerprint}
    backoff = ctx.get('plugins_backoff', DEFAULT_PLUGINS_BACKOFF)
    if _attempt_blocks(pre.get('plugins_attempt'), identity, blocking, backoff):
        return _with_drift({'status': 'plugins_failed', **base}, [], plugin_drift)
    bundle = build_bundle(ctx['repo'], profile, applied['generation'], ctx['issued_at'], 'converge', plugins=True,
                           features=features)
    result = push(entry, _signed(bundle, ctx['signing_key']), ctx['ssh_key'], env=ctx['env'],
                  timeout=plugin_timeout(ctx))
    verdict = classify(result, host_id, applied['generation'], digest)
    if verdict == 'applied':
        after, measured = _post_apply_plugins(result.reply, plugin_drift)
        failed = measured and _blocking(after)
        return _with_drift({'status': 'plugins_failed' if failed or not measured else 'applied', **base}, [], after)
    if verdict == 'rejected':
        error = {'code': _error_code(result.reply), 'message': _error_message(result.reply)}
        return _with_drift({'status': 'rejected', **base, 'error': error}, [], plugin_drift)
    error = {'code': 'unknown', 'message': f'plugin retry outcome {result.transport or "unclear"}'}
    return _with_drift({'status': 'unknown', **base, 'error': error}, [], plugin_drift)


def _fail(store, host_id, generation, digest, status, code, message, drift=None, plugin_drift=None):
    store.record_result(host_id, generation, {'status': status, 'error': {'code': code, 'message': message}})
    return _with_drift({'status': status, 'generation': generation, 'digest': digest,
                        'error': {'code': code, 'message': message}}, drift or [], plugin_drift)


def _age(since, now):
    parse = lambda text: datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)  # noqa: E731
    return (parse(now) - parse(since)).total_seconds()


def _offline(store, host_id, ctx, exc):
    """Status offline while the last contact (or first appearance) is within the threshold, else an error."""
    since = store.record_contact(host_id, reached=False)
    limit = ctx.get('offline_after', DEFAULT_OFFLINE_AFTER)
    if _age(since, store.clock()) > limit:
        message = f'{exc}; no contact since {since}'
        return {'status': 'error', 'since': since, 'error': {'code': 'offline_expired', 'message': message}}
    return {'status': 'offline', 'since': since, 'error': {'code': 'offline', 'message': str(exc)}}


def _offline_outcome(store, host_id, ctx, exc):
    """_offline, kept inside the per-host boundary: a store failure while recording the contact (or a
    corrupt stored timestamp) marks this host as an error instead of stopping the whole run."""
    try:
        return _offline(store, host_id, ctx, exc)
    except (HubError, OSError, ValueError) as err:
        message = f'{exc}; recording contact failed ({type(err).__name__})'
        return {'status': 'error', 'error': {'code': 'store_error', 'message': message[:500]}}


def plan_host(ctx, host_id, entry, harnesses, plugins=False):
    """Ask one host for its plan (read-only `plan` op; nothing is allocated or stored).

    The same signed status preflight as reconcile runs first (without a store), so the plan bundle is rendered
    with the features the receiver advertises and shows what an apply would really send. The receiver's own
    reply comes back unchanged, plus a `hub` block: the features, the hub's notes and the MCP servers per harness."""
    profile = profile_for(host_id, entry, harnesses)
    servers = mcp_lists(ctx['repo'], profile['harnesses'])
    features = _features(_preflight(ctx, None, host_id, entry, profile))
    bundle = build_bundle(ctx['repo'], profile, 0, ctx['issued_at'], 'plan', plugins=plugins, features=features)
    result = push(entry, _signed(bundle, ctx['signing_key']), ctx['ssh_key'], env=ctx['env'], timeout=ctx['timeout'])
    if result.reply is None:
        raise HostError('unreachable', f'plan failed ({result.transport or "invalid reply"})')
    summary = bundle.summary
    notes = [*summary['notes'], *_upgrade_notes(servers, features)]
    return {**result.reply, 'hub': {'features': features, 'notes': notes, 'mcp': summary.get('mcp', {})}}


def reconcile(store, inventory, ctx, only=None):
    """Yield one result dict per host, in host order. Never raises for a single host's failure."""
    for host_id in store.list():
        if only and host_id != only:
            continue
        try:
            subscription = store.get(host_id)
            if subscription is None or not subscription['subscription'].get('enabled', True):
                continue
            if host_id not in inventory:
                raise HostError('not_in_inventory', 'the host is not in the inventory')
            outcome = reconcile_host(ctx, store, host_id, inventory[host_id],
                                     subscription['subscription']['harnesses'],
                                     subscription['subscription'].get('plugins', False))
        except HostOffline as exc:
            outcome = _offline_outcome(store, host_id, ctx, exc)
        except HostError as exc:
            outcome = {'status': 'error', 'error': {'code': exc.code, 'message': str(exc)}}
        except HubError as exc:
            outcome = {'status': 'error', 'error': {'code': 'hub_error', 'message': str(exc)[:500]}}
        except OSError as exc:
            outcome = {'status': 'error', 'error': {'code': 'os_error', 'message': type(exc).__name__}}
        yield {'host': host_id, **outcome}

__all__ = ['DEFAULT_OFFLINE_AFTER', 'DEFAULT_TIMEOUT', 'HEALTHY_STATUSES', 'OK_STATUSES', 'HostError', 'HostOffline',
           'plan_host', 'reconcile', 'reconcile_host']
