"""kstack-hub serve: the reconcile loop. Unit tests drive serve.run in process; the rest run the CLI
against the fake `ssh` shim from test_kstack_hub_reconcile (no host is contacted)."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kstack_apply import protocol  # noqa: E402
from kstack_hub import HubError  # noqa: E402
from kstack_hub import serve  # noqa: E402
from test_kstack_hub_reconcile import ROOT, SHA, Lab, lab  # noqa: E402,F401


class Store:
    def __init__(self, hosts):
        self.hosts = hosts

    def list(self):
        if isinstance(self.hosts, Exception):
            raise self.hosts
        return list(self.hosts)


def run(store, reconcile_fn, cycles=1, inventory=lambda: {}, ctx=None, once=None):
    """Run serve.run, stopping after `cycles` cycles. Returns (code, emitted lines, ctx calls)."""
    lines, made = [], []
    stop = threading.Event()

    def make_ctx():
        made.append(len(made))
        return {'n': len(made)} if ctx is None else ctx

    def emit(record):
        lines.append(record)
        if record.get('event') == 'cycle_end' and sum(r.get('event') == 'cycle_end' for r in lines) >= cycles:
            stop.set()

    code = serve.run(store, inventory, make_ctx, interval=0.01, once=cycles == 1 if once is None else once,
                     stop=stop, emit=emit, reconcile_fn=reconcile_fn)
    return code, lines, made


def ok(store, inventory, ctx, only=None):
    yield {'host': only, 'status': 'applied', 'generation': 1}


def hosts_of(lines):
    return [r['host'] for r in lines if 'host' in r]


@pytest.mark.parametrize('exc', [protocol.ProtocolError('bad'), protocol.UnsafeTar('bad'), RuntimeError('boom'),
                                 KeyError('k')])
def test_unexpected_host_error_does_not_stop_the_cycle(exc):
    def flaky(store, inventory, ctx, only=None):
        if only == 'broken-host':
            raise exc
        yield from ok(store, inventory, ctx, only)

    code, lines, _ = run(Store(['broken-host', 'main-host']), flaky)
    assert code == 1
    by_host = {r['host']: r for r in lines if 'host' in r}
    assert by_host['broken-host']['status'] == 'error'
    assert by_host['broken-host']['error']['code'] == 'internal_error'
    assert by_host['broken-host']['error']['message'] == type(exc).__name__
    assert by_host['main-host']['status'] == 'applied'


def test_once_all_ok_returns_zero():
    code, lines, _ = run(Store(['main-host', 'second-host']), ok)
    assert code == 0 and hosts_of(lines) == ['main-host', 'second-host']


def test_every_cycle_gets_a_fresh_context_and_inventory():
    seen = []

    def record(store, inventory, ctx, only=None):
        seen.append((inventory['n'], ctx['n']))
        yield from ok(store, inventory, ctx, only)

    loads = []

    def inventory():
        loads.append(1)
        return {'n': len(loads)}

    code, _, made = run(Store(['main-host']), record, cycles=3, inventory=inventory)
    assert code == 0
    assert seen == [(1, 1), (2, 2), (3, 3)] and len(made) == 3


def test_inventory_failure_is_logged_and_the_loop_goes_on():
    loads = []

    def inventory():
        loads.append(1)
        if len(loads) == 1:
            raise HubError('inventory: bad JSON')
        return {}

    code, lines, _ = run(Store(['main-host']), ok, cycles=2, inventory=inventory)
    assert code == 0
    errors = [r for r in lines if r.get('event') == 'cycle_error']
    assert len(errors) == 1 and errors[0]['error'] == {'code': 'hub_error', 'message': 'inventory: bad JSON'}
    assert hosts_of(lines) == ['main-host']   # only the second cycle reached the host


def test_store_failure_is_logged_without_details():
    code, lines, _ = run(Store(OSError('/secret/path')), ok)
    assert code == 1
    [error] = [r for r in lines if r.get('event') == 'cycle_error']
    assert error['error'] == {'code': 'internal_error', 'message': 'OSError'}


def test_stop_finishes_the_current_host_and_skips_the_rest():
    stop_holder = {}

    def stopping(store, inventory, ctx, only=None):
        stop_holder['stop'].set()          # a signal arrives while this host runs
        yield from ok(store, inventory, ctx, only)

    stop = threading.Event()
    stop_holder['stop'] = stop
    lines = []
    code = serve.run(Store(['main-host', 'second-host']), lambda: {}, lambda: {}, interval=60, once=False,
                     stop=stop, emit=lines.append, reconcile_fn=stopping)
    assert code == 0
    assert hosts_of(lines) == ['main-host']


def test_disabled_host_yields_nothing_and_is_not_an_error():
    def nothing(store, inventory, ctx, only=None):
        return iter(())

    code, lines, _ = run(Store(['quiet-host']), nothing)
    assert code == 0 and hosts_of(lines) == []


@pytest.mark.parametrize('interval', ['0', '-5', 'nan', 'inf'])
def test_interval_must_be_positive(interval, capsys):
    from kstack_hub.__main__ import main
    code = main(['serve', '--inventory', '/nonexistent', '--store', '/nonexistent', '--source-sha', SHA,
                 '--signing-key', 'k', '--ssh-key', 'k', '--interval', interval])
    assert code == 1 and 'interval' in capsys.readouterr().err


# --- the CLI against the ssh shim ----------------------------------------------------------------

def serve_argv(lab, *extra):
    return [sys.executable, str(ROOT / 'scripts/kstack-hub'), 'serve', '--inventory', str(lab.inventory),
            '--store', str(lab.store_dir), '--repo', str(lab.repo), '--source-sha', SHA,
            '--signing-key', str(lab.signing_key), '--ssh-key', str(lab.ssh_key), *extra]


def host_lines(stdout):
    return {r['host']: r for r in map(json.loads, stdout.splitlines()) if 'host' in r}


def test_once_reports_each_host_and_never_key_material(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['fail:Permission denied (publickey).'])
    home = lab.add_host('main-host', '10.0.0.10')
    proc = subprocess.run(serve_argv(lab, '--once'), capture_output=True, text=True, env=lab.env, timeout=60)
    assert proc.returncode == 1, proc.stderr
    results = host_lines(proc.stdout)
    assert results['broken-host']['status'] == 'error'
    assert results['main-host']['status'] == 'applied'
    assert (home / '.pi/agent/extensions/alpha.ts').exists()
    secret_lines = [line for key in (lab.ssh_key, lab.signing_key) for line in key.read_text().splitlines()
                    if line and 'PRIVATE KEY' not in line]
    seen = proc.stdout + proc.stderr
    assert 'PRIVATE KEY' not in seen and all(line not in seen for line in secret_lines)
    assert all(json.loads(line) for line in proc.stdout.splitlines())   # every stdout line is JSON


def test_once_all_ok_exits_zero(lab):
    lab.add_host('main-host', '10.0.0.10')
    proc = subprocess.run(serve_argv(lab, '--once'), capture_output=True, text=True, env=lab.env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert host_lines(proc.stdout)['main-host']['status'] == 'applied'


def wait_for(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError('condition not reached')


def test_sigterm_while_idle_exits_zero_quickly(lab):
    lab.add_host('main-host', '10.0.0.10')
    proc = subprocess.Popen(serve_argv(lab, '--interval', '300'), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=lab.env)
    try:
        first = proc.stdout.readline()
        assert json.loads(first)['host'] == 'main-host'
        for line in proc.stdout:
            if json.loads(line).get('event') == 'cycle_end':
                break
        started = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
        assert time.monotonic() - started < 5
    finally:
        proc.kill()
        proc.wait()


def test_sigterm_during_a_host_finishes_it_then_exits(lab):
    lab.add_host('a-host', '10.0.0.10', modes=['normal', 'sleep', 'normal'])
    lab.add_host('b-host', '10.0.0.11')
    proc = subprocess.Popen(serve_argv(lab, '--interval', '300', '--timeout', '2'), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=lab.env)
    try:
        wait_for(lambda: len(lab.calls()) >= 2)       # preflight done, the apply push is running
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
        results = host_lines(out)
        assert list(results) == ['a-host']
        assert results['a-host']['status'] == 'rejected'   # timed out, then probed: recorded as not applied
        assert all(call[-1] == 'example@10.0.0.10' for call in lab.calls())
    finally:
        proc.kill()
        proc.wait()
