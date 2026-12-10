"""Local, read-only listing of the retained transaction backups.

Run as `python -m kstack_apply.backups` on the client. It reads only local state, takes no
arguments and no input from the network, and never changes anything.
"""
from __future__ import annotations

import json
import os
import sys

from . import storage
from .core import Config
from .protocol import ProtocolError


def listing(cfg):
    # Same window the pruning keeps; a transaction that touched only missing paths has no backup dir.
    records = storage.journal_records(cfg.state)[-cfg.backup_keep:]
    return [{'id': record['id'], 'op': record.get('op'), 'generation': record.get('generation'),
             'digest': record.get('digest'), 'time': record.get('time'),
             'paths': [item['path'] for item in record.get('ops', [])]}
            for record in reversed(records)]


def main():
    try:
        cfg = Config(dict(os.environ))
        json.dump({'ok': True, 'backups': listing(cfg)}, sys.stdout, indent=2)
    except (ProtocolError, OSError, ValueError) as exc:
        json.dump({'ok': False, 'error': str(exc)}, sys.stdout)
        sys.stdout.write('\n')
        return 1
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
