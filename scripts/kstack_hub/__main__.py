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
from .sign import sign
from kstack_apply import protocol

REPO = Path(__file__).resolve().parents[2]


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


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        (render if args.command == 'render' else inspect)(args)
    except (HubError, protocol.ProtocolError, protocol.UnsafeTar, OSError) as exc:
        message = str(exc) if isinstance(exc, (HubError, protocol.ProtocolError)) else type(exc).__name__
        print(f'kstack-hub: {message}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
