"""kstack-hub serve liveness: serve touches a heartbeat file after every cycle, whatever the cycle's
outcome, and `kstack-hub heartbeat-check --max-age N` turns the file's age into a probe exit code."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kstack_hub import heartbeat, serve  # noqa: E402
from test_kstack_hub_reconcile import ROOT, lab  # noqa: E402,F401
from test_kstack_hub_serve import Store, ok, serve_argv  # noqa: E402

HUB = [sys.executable, str(ROOT / 'scripts/kstack-hub')]


def failing(store, inventory, ctx, only=None):
    raise RuntimeError('boom')


def drive(beat, store, reconcile_fn, inventory=lambda: {}, cycles=3):
    """Run serve.run for `cycles` cycles; at every cycle_end note whether the beat exists, then remove it."""
    lines, seen = [], []
    stop = threading.Event()

    def emit(record):
        lines.append(record)
        if record.get('event') == 'cycle_end':
            seen.append(beat.exists())
            beat.unlink(missing_ok=True)
            if len(seen) >= cycles:
                stop.set()

    code = serve.run(store, inventory, lambda: {}, interval=0.01, stop=stop, emit=emit,
                     reconcile_fn=reconcile_fn, heartbeat=beat)
    return code, lines, seen


def broken_inventory():
    raise ValueError('no inventory')


@pytest.mark.parametrize('store, reconcile_fn, inventory', [
    (Store(['main-host']), ok, lambda: {}),
    (Store(['main-host', 'other-host']), failing, lambda: {}),
    (Store(['main-host']), ok, broken_inventory),
    (Store(RuntimeError('store down')), ok, lambda: {}),
], ids=['healthy', 'every-host-failed', 'inventory-failed', 'store-failed'])
def test_every_cycle_beats_whatever_its_outcome(tmp_path, store, reconcile_fn, inventory):
    code, _, seen = drive(tmp_path / 'beat', store, reconcile_fn, inventory)
    assert code == 0 and seen == [True, True, True]


def test_no_heartbeat_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    serve.run(Store(['main-host']), lambda: {}, lambda: {}, interval=0.01, once=True, emit=lambda r: None,
              reconcile_fn=ok)
    assert list(tmp_path.iterdir()) == []


def test_unwritable_heartbeat_is_reported_and_the_loop_goes_on(tmp_path):
    beat = tmp_path / 'missing-dir' / 'beat'
    code, lines, seen = drive(beat, Store(['main-host']), ok, cycles=2)
    assert code == 0 and seen == [False, False]
    errors = [r for r in lines if r.get('event') == 'heartbeat_error']
    assert len(errors) == 2 and errors[0]['error'] == {'code': 'heartbeat_error', 'message': 'FileNotFoundError'}
    assert [r['host'] for r in lines if 'host' in r] == ['main-host', 'main-host']


def test_beat_refreshes_an_old_file(tmp_path):
    beat = tmp_path / 'beat'
    beat.write_text('')
    os.utime(beat, (1000, 1000))
    heartbeat.beat(beat)
    assert time.time() - beat.stat().st_mtime < 60


def test_fresh_reports_age_against_max_age(tmp_path):
    beat = tmp_path / 'beat'
    assert not heartbeat.fresh(beat, 60)
    heartbeat.beat(beat)
    assert heartbeat.fresh(beat, 60)
    now = time.time()
    os.utime(beat, (now - 120, now - 120))
    assert not heartbeat.fresh(beat, 60)
    assert heartbeat.fresh(beat, 600)


def check(env_extra=None, *args):
    env = {k: v for k, v in os.environ.items() if k != 'KSTACK_HUB_HEARTBEAT'}
    env.update(env_extra or {})
    return subprocess.run([*HUB, 'heartbeat-check', *args], capture_output=True, text=True, env=env)


def test_heartbeat_check_cli(tmp_path):
    beat = tmp_path / 'beat'
    assert check(None, '--heartbeat', str(beat), '--max-age', '60').returncode == 1   # missing
    heartbeat.beat(beat)
    assert check(None, '--heartbeat', str(beat), '--max-age', '60').returncode == 0
    now = time.time()
    os.utime(beat, (now - 120, now - 120))
    stale = check(None, '--heartbeat', str(beat), '--max-age', '60')
    assert stale.returncode == 1 and 'stale' in stale.stderr
    assert check({'KSTACK_HUB_HEARTBEAT': str(beat)}, '--max-age', '600').returncode == 0


@pytest.mark.parametrize('args', [['--max-age', '60'], ['--heartbeat', 'x', '--max-age', '0'],
                                  ['--heartbeat', 'x', '--max-age', 'nan']])
def test_heartbeat_check_rejects_bad_arguments(args):
    proc = check(None, *args)
    assert proc.returncode != 0 and proc.stderr


def test_serve_cli_writes_the_heartbeat(lab, tmp_path):
    beat = tmp_path / 'beat'
    lab.add_host('broken-host', '10.0.0.11', modes=['fail:Permission denied (publickey).'])
    proc = subprocess.run(serve_argv(lab, '--once', '--heartbeat', str(beat)), capture_output=True,
                          text=True, env=lab.env, timeout=60)
    assert proc.returncode == 1 and beat.exists()
    beat.unlink()
    env = dict(lab.env, KSTACK_HUB_HEARTBEAT=str(beat))
    proc = subprocess.run(serve_argv(lab, '--once'), capture_output=True, text=True, env=env, timeout=60)
    assert beat.exists(), proc.stderr
    assert any(json.loads(line).get('event') == 'cycle_end' for line in proc.stdout.splitlines())
