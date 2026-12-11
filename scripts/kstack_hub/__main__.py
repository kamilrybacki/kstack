"""kstack-hub CLI: render (and sign) a bundle for one host, or inspect one."""
import argparse
import json
import math
import os
import signal
from pathlib import Path
import sys
import tempfile
import threading

from . import HubError
from .bundle import build_bundle, envelope
from .profile import load_profile
from .heartbeat import fresh
from .inventory import load_inventory
from .push import DEFAULT_PLUGINS_TIMEOUT, DEFAULT_TIMEOUT
from .reconcile import DEFAULT_OFFLINE_AFTER, DEFAULT_PLUGINS_BACKOFF, HEALTHY_STATUSES, plan_host, reconcile as run_reconcile
from .serve import run as run_serve
from .sign import sign
from .kubestore import KubeStore
from .store import FileStore, utc_now
from kstack_apply import protocol

REPO = Path(__file__).resolve().parents[2]


def _store_args(parser):
    parser.add_argument('--store-kind', choices=('file', 'kube'),
                        default=os.environ.get('KSTACK_HUB_STORE_KIND') or 'file')
    parser.add_argument('--store', help='file store directory (--store-kind file)')
    parser.add_argument('--namespace', default=os.environ.get('KSTACK_HUB_NAMESPACE') or None,
                        help='namespace of the KstackSubscription objects (--store-kind kube); '
                             'defaults to the service account namespace')


def _open_store(args):
    if args.store_kind == 'kube':
        if args.store:
            raise HubError('--store is only for --store-kind file')
        return KubeStore(namespace=args.namespace)
    if args.namespace is not None:
        raise HubError('--namespace is only for --store-kind kube')
    if not args.store:
        raise HubError('--store is required with --store-kind file')
    return FileStore(args.store)


def _push_args(parser):
    parser.add_argument('--inventory', required=True)
    _store_args(parser)
    parser.add_argument('--repo', default=str(REPO))
    source_sha = os.environ.get('KSTACK_HUB_SOURCE_SHA')
    parser.add_argument('--source-sha', default=source_sha, required=not source_sha)
    parser.add_argument('--signing-key', default=os.environ.get('KSTACK_HUB_SIGNING_KEY'))
    parser.add_argument('--ssh-key', default=os.environ.get('KSTACK_HUB_SSH_KEY'))
    parser.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument('--plugins-backoff', type=int,
                        default=int(os.environ.get('KSTACK_HUB_PLUGINS_BACKOFF') or DEFAULT_PLUGINS_BACKOFF),
                        help='seconds before a bundle whose plugin steps failed is retried (0 retries every cycle)')
    parser.add_argument('--plugins-timeout', type=int,
                        default=int(os.environ.get('KSTACK_HUB_PLUGINS_TIMEOUT') or DEFAULT_PLUGINS_TIMEOUT),
                        help='SSH timeout in seconds for pushes that carry plugin steps (must exceed the receiver budget)')
    parser.add_argument('--offline-days', type=float, default=os.environ.get('KSTACK_HUB_OFFLINE_DAYS') or DEFAULT_OFFLINE_AFTER / 86400,
                        help='days a host may stay offline (no contact) before the hub reports unhealthy')


def _parser():
    parser = argparse.ArgumentParser(prog='kstack-hub')
    sub = parser.add_subparsers(dest='command', required=True)
    render = sub.add_parser('render', help='render and sign a bundle for one host profile')
    render.add_argument('--profile', required=True)
    render.add_argument('--generation', required=True, type=int)
    render.add_argument('--issued-at', required=True)
    render.add_argument('--op', choices=('apply', 'status', 'plan', 'converge'), default='apply')
    render.add_argument('--plugins', action='store_true',
                        help='render with plugin execution on (the subscription plugins flag)')
    render.add_argument('--signing-key', default=os.environ.get('KSTACK_HUB_SIGNING_KEY'))
    render.add_argument('--repo', default=str(REPO))
    render.add_argument('--out', help='output file; stdout when omitted')
    rec = sub.add_parser('reconcile', help='push the rendered bundle to every enabled subscription (one shot)')
    _push_args(rec)
    rec.add_argument('--host')
    rec.add_argument('--issued-at')
    plan = sub.add_parser('plan', help='ask one host for its read-only plugin/settings plan')
    _push_args(plan)
    plan.add_argument('--host', required=True)
    plan.add_argument('--issued-at')
    srv = sub.add_parser('serve', help='reconcile every subscription each --interval seconds until SIGTERM')
    _push_args(srv)
    srv.add_argument('--interval', type=float, default=os.environ.get('KSTACK_HUB_INTERVAL') or '300')
    srv.add_argument('--once', action='store_true', help='run one cycle and exit (1 when any host failed)')
    srv.add_argument('--heartbeat', default=os.environ.get('KSTACK_HUB_HEARTBEAT'),
                     help='file touched at the end of every cycle (off when unset)')
    beat = sub.add_parser('heartbeat-check', help='exit 0 when the serve heartbeat is younger than --max-age seconds')
    beat.add_argument('--heartbeat', default=os.environ.get('KSTACK_HUB_HEARTBEAT'))
    beat.add_argument('--max-age', required=True, type=float)
    state = sub.add_parser('state', help='print stored subscription state')
    _store_args(state)
    state.add_argument('--host')
    subscribe = sub.add_parser('subscribe', help='create or update a subscription')
    _store_args(subscribe)
    subscribe.add_argument('--host', required=True)
    subscribe.add_argument('--harnesses', required=True, help='comma-separated harness names')
    subscribe.add_argument('--disable', action='store_true')
    subscribe.add_argument('--plugins', action='store_true',
                           help='let the receiver execute the plugin manifest (without it the hub only reports drift)')
    inspect = sub.add_parser('inspect', help='decode a bundle and list its header and members')
    inspect.add_argument('file')
    return parser


def _write(path, data):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def render(args):
    profile = load_profile(args.profile)
    bundle = build_bundle(args.repo, profile, args.generation, args.issued_at, args.op, plugins=args.plugins)
    data = envelope(bundle, sign(bundle.raw, args.signing_key))
    summary = json.dumps(bundle.summary, sort_keys=True)
    if args.out:
        _write(args.out, data)
        print(summary)
    else:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        print(summary, file=sys.stderr)


def inspect(args):
    with open(args.file, 'rb') as handle:
        header, _raw, signature, tar = protocol.decode(handle)
    members = sorted(protocol.validate_tar(tar)) if tar else []
    print(json.dumps({'header': header, 'signature_bytes': len(signature), 'members': members}, indent=2, sort_keys=True))


def _check_push_args(args):
    if args.timeout <= 0:
        raise HubError('timeout must be positive')
    if args.plugins_backoff < 0:
        raise HubError('plugins backoff must not be negative')
    if args.plugins_timeout <= 0:
        raise HubError('plugins timeout must be positive')
    if not math.isfinite(args.offline_days) or args.offline_days <= 0:
        raise HubError('offline days must be a positive number')
    if not args.signing_key:
        raise HubError('a signing key is required (--signing-key or KSTACK_HUB_SIGNING_KEY)')
    if not args.ssh_key:
        raise HubError('an SSH key is required (--ssh-key or KSTACK_HUB_SSH_KEY)')


def _context(args, issued_at=None):
    return {'repo': args.repo, 'source_sha': args.source_sha, 'signing_key': args.signing_key,
            'ssh_key': args.ssh_key, 'issued_at': issued_at or utc_now(), 'timeout': args.timeout,
            'plugins_backoff': args.plugins_backoff, 'plugins_timeout': args.plugins_timeout,
            'offline_after': args.offline_days * 86400, 'env': dict(os.environ)}


def _emit(record):
    print(json.dumps(record, sort_keys=True), flush=True)


def reconcile(args):
    _check_push_args(args)
    store = _open_store(args)
    inventory = load_inventory(args.inventory)
    ctx = _context(args, args.issued_at)
    failed = False
    for result in run_reconcile(store, inventory, ctx, only=args.host):
        failed = failed or result['status'] not in HEALTHY_STATUSES
        _emit(result)
    return 1 if failed else 0


def plan(args):
    _check_push_args(args)
    subscription = _open_store(args).get(args.host)
    inventory = load_inventory(args.inventory)
    if subscription is None or args.host not in inventory:
        raise HubError(f'{args.host} needs both a subscription and an inventory entry')
    spec = subscription['subscription']
    _emit(plan_host(_context(args, args.issued_at), args.host, inventory[args.host], spec['harnesses'],
                    spec.get('plugins', False)))


def serve(args):
    if not (math.isfinite(args.interval) and args.interval > 0):
        raise HubError('interval must be positive')
    _check_push_args(args)
    store = _open_store(args)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    return run_serve(store, lambda: load_inventory(args.inventory), lambda: _context(args), args.interval,
                     once=args.once, stop=stop, emit=_emit, heartbeat=args.heartbeat or None)


def heartbeat_check(args):
    if not args.heartbeat:
        raise HubError('heartbeat path required (--heartbeat or KSTACK_HUB_HEARTBEAT)')
    if not (math.isfinite(args.max_age) and args.max_age > 0):
        raise HubError('max-age must be positive')
    if fresh(args.heartbeat, args.max_age):
        return 0
    state = 'stale' if os.path.exists(args.heartbeat) else 'missing'
    print(f'kstack-hub: heartbeat {state}: {args.heartbeat}', file=sys.stderr)
    return 1


def state(args):
    store = _open_store(args)
    if args.host:
        view = store.get(args.host)
        if view is None:
            raise HubError(f'no subscription for {args.host}')
        print(json.dumps(view, indent=2, sort_keys=True))
    else:
        print(json.dumps({host: store.get(host) for host in store.list()}, indent=2, sort_keys=True))


def subscribe(args):
    harnesses = [h.strip() for h in args.harnesses.split(',') if h.strip()]
    _open_store(args).set_subscription(args.host, harnesses, enabled=not args.disable, plugins=args.plugins)


COMMANDS = {'heartbeat-check': heartbeat_check, 'render': render, 'inspect': inspect, 'plan': plan, 'reconcile': reconcile, 'serve': serve, 'state': state, 'subscribe': subscribe}


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        code = COMMANDS[args.command](args)
    except (HubError, protocol.ProtocolError, protocol.UnsafeTar, OSError) as exc:
        message = str(exc) if isinstance(exc, (HubError, protocol.ProtocolError)) else type(exc).__name__
        print(f'kstack-hub: {message}', file=sys.stderr)
        return 1
    return code or 0


if __name__ == '__main__':
    sys.exit(main())
