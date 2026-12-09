"""kstack-hub CLI: render (and sign) a bundle for one host, or inspect one."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from . import HubError
from .bundle import build_bundle, envelope
from .profile import load_profile
from .inventory import load_inventory
from .push import DEFAULT_TIMEOUT
from .reconcile import OK_STATUSES, reconcile as run_reconcile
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


def _parser():
    parser = argparse.ArgumentParser(prog='kstack-hub')
    sub = parser.add_subparsers(dest='command', required=True)
    render = sub.add_parser('render', help='render and sign a bundle for one host profile')
    render.add_argument('--profile', required=True)
    render.add_argument('--generation', required=True, type=int)
    render.add_argument('--issued-at', required=True)
    render.add_argument('--op', choices=('apply', 'status'), default='apply')
    render.add_argument('--signing-key', default=os.environ.get('KSTACK_HUB_SIGNING_KEY'))
    render.add_argument('--repo', default=str(REPO))
    render.add_argument('--out', help='output file; stdout when omitted')
    rec = sub.add_parser('reconcile', help='push the rendered bundle to every enabled subscription (one shot)')
    rec.add_argument('--inventory', required=True)
    _store_args(rec)
    rec.add_argument('--repo', default=str(REPO))
    rec.add_argument('--source-sha', required=True)
    rec.add_argument('--signing-key', default=os.environ.get('KSTACK_HUB_SIGNING_KEY'))
    rec.add_argument('--ssh-key', default=os.environ.get('KSTACK_HUB_SSH_KEY'))
    rec.add_argument('--host')
    rec.add_argument('--issued-at')
    rec.add_argument('--timeout', type=int, default=DEFAULT_TIMEOUT)
    state = sub.add_parser('state', help='print stored subscription state')
    _store_args(state)
    state.add_argument('--host')
    subscribe = sub.add_parser('subscribe', help='create or update a subscription')
    _store_args(subscribe)
    subscribe.add_argument('--host', required=True)
    subscribe.add_argument('--harnesses', required=True, help='comma-separated harness names')
    subscribe.add_argument('--disable', action='store_true')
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
    bundle = build_bundle(args.repo, profile, args.generation, args.issued_at, args.op)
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


def reconcile(args):
    if args.timeout <= 0:
        raise HubError('timeout must be positive')
    if not args.signing_key:
        raise HubError('a signing key is required (--signing-key or KSTACK_HUB_SIGNING_KEY)')
    if not args.ssh_key:
        raise HubError('an SSH key is required (--ssh-key or KSTACK_HUB_SSH_KEY)')
    store = _open_store(args)
    inventory = load_inventory(args.inventory)
    ctx = {'repo': args.repo, 'source_sha': args.source_sha, 'signing_key': args.signing_key,
           'ssh_key': args.ssh_key, 'issued_at': args.issued_at or utc_now(), 'timeout': args.timeout,
           'env': dict(os.environ)}
    failed = False
    for result in run_reconcile(store, inventory, ctx, only=args.host):
        failed = failed or result['status'] not in OK_STATUSES
        print(json.dumps(result, sort_keys=True), flush=True)
    return 1 if failed else 0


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
    _open_store(args).set_subscription(args.host, harnesses, enabled=not args.disable)


COMMANDS = {'render': render, 'inspect': inspect, 'reconcile': reconcile, 'state': state, 'subscribe': subscribe}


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
