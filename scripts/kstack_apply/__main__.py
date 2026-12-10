"""Forced-command entry point. All operation input comes from stdin, never argv."""
import json
import os
import sys

from .core import Config, execute
from .protocol import (MAX_BUNDLE, MAX_HEADER, MAX_SIGNATURE, ProtocolError, UnsafeTar,
                       check_header, decode, read_exact, read_field, validate_tar, verify)


def main():
    result = {'ok': False, 'op': None, 'host': None, 'generation': None,
              'digest': None, 'applied': {'written': [], 'merged': [], 'pruned': []},
              'candidates': [], 'preflight': {}}
    try:
        cfg = Config(dict(os.environ))
        result['host'] = cfg.host
        result['preflight'] = cfg.preflight()
        if cfg.subscription is not None:
            result['subscription'] = cfg.subscription
        header, raw, signature, bundle = decode(sys.stdin.buffer)
        result['op'] = header.get('op')
        check_header(header, bundle, cfg.host)
        if header['op'] == 'recover':
            if 'SSH_CONNECTION' in cfg.env or 'SSH_ORIGINAL_COMMAND' in cfg.env:
                raise ProtocolError('recover forbidden over SSH')
        else:
            verify(raw, signature, cfg.allowed)
        execute(header, bundle, cfg, result)
        result['ok'] = True
    except Exception as exc:
        # Do not echo parser excerpts, commands, signature output or file contents.
        result['error'] = {'code': getattr(exc, 'code', 'invalid_request'),
                           'message': str(exc) if isinstance(exc, ProtocolError)
                           else f'receiver could not complete operation ({type(exc).__name__})'}
    print(json.dumps(result, separators=(',', ':')))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
