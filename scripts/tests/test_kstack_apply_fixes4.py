"""Round four: committed means committed, descriptor-relative maintenance, status fields. Fixtures only."""
import errno
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed, status
from test_kstack_apply_fixes3 import config, header_for


def journaled_but_unsettled(client, monkeypatch, content=b'one'):
    """Apply once with a journal write whose directory sync fails after the rename became visible."""
    from kstack_apply import core, storage
    bundle = archive([('payload', 'file', content)])
    cfg = config(client)
    real = storage.atomic_write

    def late_failure(path, data, **kwargs):
        real(path, data, **kwargs)
        if Path(path).name == 'journal.jsonl':
            raise OSError(errno.EIO, 'directory fsync failed')

    monkeypatch.setattr(storage, 'atomic_write', late_failure)
    with pytest.raises(OSError):
        core.execute(header_for(bundle, managed(client, [('payload', 'tool')]), 1), bundle, cfg, {})
    monkeypatch.setattr(storage, 'atomic_write', real)
    assert (cfg.state / 'pending.json').exists()
    return cfg


def fail_first_directory_sync(monkeypatch):
    from kstack_apply import storage
    real = os.fsync
    calls = []

    def flaky(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not calls:
            calls.append(fd)
            raise OSError(errno.EIO, 'directory sync failed')
        return real(fd)

    monkeypatch.setattr(storage.os, 'fsync', flaky)
    return calls


# --- H1: a visible journal record is committed; recover never undoes it ---------------------------------

def test_recover_never_undoes_a_journaled_record_when_the_settle_sync_fails(client, monkeypatch):
    from kstack_apply import core, storage
    cfg = journaled_but_unsettled(client, monkeypatch)
    assert (client.home / 'tool').read_bytes() == b'one'
    calls = fail_first_directory_sync(monkeypatch)
    with pytest.raises(Exception):
        core.execute({'op': 'recover'}, b'', cfg, {})
    assert calls, 'the settle directory sync was never reached'
    assert (cfg.state / 'pending.json').exists()
    assert (client.home / 'tool').read_bytes() == b'one'
    assert not (cfg.state / 'recovered.json').exists()
    monkeypatch.undo()
    result = {}
    core.execute({'op': 'recover'}, b'', cfg, result)
    assert not (cfg.state / 'pending.json').exists()
    assert 'error' not in result
