"""Round five: a settled commit ends recovery; manifest GC removes leaves only. Fixtures only."""
import os
import pytest
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import client  # noqa: F401  (client is a fixture)
from test_kstack_apply_fixes4 import fail_first_directory_sync, journaled_but_unsettled, settled_apply


def journal_ops(cfg):
    lines = (cfg.state / 'journal.jsonl').read_text().splitlines()
    return [json.loads(line)['op'] for line in lines if line.strip()]


@pytest.mark.skipif(os.name == 'nt', reason='directory fsync is a POSIX durability step; Windows cannot open a directory for sync')
def test_a_retry_that_settles_a_committed_apply_does_not_reverse_it(client, monkeypatch):
    from kstack_apply import core
    cfg = journaled_but_unsettled(client, monkeypatch)
    ops_before = journal_ops(cfg)
    pointer_before = (cfg.state / 'current').resolve()
    calls = fail_first_directory_sync(monkeypatch)
    result = {}
    try:
        core.execute({'op': 'recover'}, b'', cfg, result)
    except Exception:
        pass
    assert calls, 'the settle directory sync was never reached'
    assert (cfg.state / 'pending.json').exists()
    monkeypatch.undo()
    proc, out = client('recover', unsigned=True)
    assert out['ok'], out
    assert not (cfg.state / 'pending.json').exists()
    assert (client.home / 'tool').read_bytes() == b'one'
    assert (cfg.state / 'current').resolve() == pointer_before
    assert journal_ops(cfg) == ops_before


def test_manifest_gc_never_deletes_a_directory_planted_at_a_manifest_path(client):
    from kstack_apply import core
    cfg = settled_apply(client)
    planted = cfg.state / 'manifests' / 'stray.json'
    planted.mkdir(parents=True)
    (planted / 'inner.txt').write_text('keep')
    core.gc_releases(cfg)
    assert (planted / 'inner.txt').read_text() == 'keep'
