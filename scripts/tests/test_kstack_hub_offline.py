"""Offline status: connect-level ssh failures mark a host offline (healthy) until its last contact is
older than the threshold; auth and host-key failures never do. Driven through the fake `ssh` shim."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kstack_hub import HubError, push as hubpush  # noqa: E402
from kstack_hub.inventory import load_inventory  # noqa: E402
from kstack_hub.reconcile import DEFAULT_OFFLINE_AFTER, reconcile  # noqa: E402
from kstack_hub.store import FileStore  # noqa: E402
from test_kstack_hub_reconcile import ISSUED, SHA, lab  # noqa: E402,F401
from test_kstack_hub_serve import Store, run as serve_run, serve_argv  # noqa: E402

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
DAY = 86400


def stamp(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def result(stderr='', transport=None, returncode=255):
    return hubpush.PushResult(None, transport or 'no_json', stderr, returncode)


@pytest.mark.parametrize('stderr', [
    'ssh: connect to host 10.0.0.10 port 22: Connection timed out',
    'ssh: connect to host 10.0.0.10 port 22: No route to host',
    'ssh: connect to host 10.0.0.10 port 22: Connection refused',
    'ssh: Could not resolve hostname host.example.invalid: Name or service not known',
    'ssh: connect to host 10.0.0.10 port 22: Network is unreachable'])
def test_connect_failures_are_offline(stderr):
    assert hubpush.classify_transport(result(stderr)) == 'offline'


@pytest.mark.parametrize('stderr', ['', 'ssh: connect to host 10.0.0.10 port 22: Connection timed out'])
def test_whole_push_timeout_is_not_offline(stderr):
    # The outer timeout fires on a receiver that connected and then hung: that is a receiver failure.
    # Connect-phase timeouts are ssh's own ConnectTimeout (exit 255 with a connect marker).
    assert hubpush.classify_transport(hubpush.PushResult(None, 'timeout', stderr, None)) is None


def test_connect_marker_needs_ssh_exit_255():
    assert hubpush.classify_transport(result('Connection refused', returncode=1)) is None


@pytest.mark.parametrize('stderr', [
    'example@10.0.0.10: Permission denied (publickey).',
    'Host key verification failed.',
    '@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\nHost key verification failed.',
    '', 'something unexpected'])
def test_auth_and_unknown_failures_are_not_offline(stderr):
    assert hubpush.classify_transport(result(stderr)) is None


def test_auth_wins_over_connect_text():
    assert hubpush.classify_transport(result('Connection refused\nPermission denied (publickey).')) is None


def test_a_json_reply_is_never_offline():
    assert hubpush.classify_transport(hubpush.PushResult({'ok': False}, None, 'Connection refused', 1)) is None


# --- reconcile -------------------------------------------------------------------------------

def run_all(lab, clock, offline_after=7 * DAY, timeout=20, store_class=FileStore):
    store = store_class(lab.store_dir, clock=clock)
    ctx = {'repo': lab.repo, 'source_sha': SHA, 'signing_key': lab.signing_key, 'ssh_key': lab.ssh_key,
           'issued_at': ISSUED, 'timeout': timeout, 'env': lab.env, 'offline_after': offline_after}
    return list(reconcile(store, load_inventory(lab.inventory), ctx)), store


def run(lab, clock, offline_after=7 * DAY, timeout=20):
    results, store = run_all(lab, clock, offline_after, timeout)
    assert len(results) == 1
    return results[0], store


def test_default_threshold_is_seven_days():
    assert DEFAULT_OFFLINE_AFTER == 7 * DAY


def test_unreachable_host_is_offline_and_counts_from_first_appearance(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['unreachable'])
    outcome, store = run(lab, lambda: stamp(T0))
    assert outcome['status'] == 'offline' and outcome['error']['code'] == 'offline'
    assert outcome['since'] == stamp(T0)
    state = store.get('main-host')
    assert state['first_seen'] == stamp(T0) and state['last_contact'] is None


def test_never_seen_host_goes_unhealthy_after_threshold_from_first_appearance(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['unreachable'] * 3)
    run(lab, lambda: stamp(T0))
    outcome, _ = run(lab, lambda: stamp(T0 + timedelta(days=7, seconds=1)))
    assert outcome['status'] == 'error' and outcome['error']['code'] == 'offline_expired'
    assert outcome['since'] == stamp(T0)


@pytest.mark.parametrize('extra,status', [(-1, 'offline'), (0, 'offline'), (1, 'error')])
def test_threshold_boundary(lab, extra, status):
    lab.add_host('main-host', '10.0.0.10')
    first, store = run(lab, lambda: stamp(T0))
    assert first['status'] == 'applied'
    assert store.get('main-host')['last_contact'] == stamp(T0)
    lab.set_modes('main-host', ['unreachable'])
    outcome, _ = run(lab, lambda: stamp(T0 + timedelta(seconds=7 * DAY + extra)))
    assert outcome['status'] == status and outcome['since'] == stamp(T0)
    if status == 'error':
        assert outcome['error']['code'] == 'offline_expired'


def test_threshold_is_configurable(lab):
    lab.add_host('main-host', '10.0.0.10')
    run(lab, lambda: stamp(T0))
    lab.set_modes('main-host', ['unreachable', 'unreachable'])
    assert run(lab, lambda: stamp(T0 + timedelta(seconds=3600)), offline_after=3600)[0]['status'] == 'offline'
    assert run(lab, lambda: stamp(T0 + timedelta(seconds=3601)), offline_after=3600)[0]['status'] == 'error'


def test_successful_contact_resets_the_clock(lab):
    lab.add_host('main-host', '10.0.0.10')
    run(lab, lambda: stamp(T0))
    mid = T0 + timedelta(days=6)
    assert run(lab, lambda: stamp(mid))[0]['status'] == 'in_sync'
    lab.set_modes('main-host', ['unreachable'])
    assert run(lab, lambda: stamp(mid + timedelta(days=7)))[0]['status'] == 'offline'


@pytest.mark.parametrize('message', [
    'Permission denied (publickey).', 'Host key verification failed.',
    'WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!'])
def test_auth_failures_are_errors_at_once(lab, message):
    lab.add_host('main-host', '10.0.0.10', modes=['fail:' + message])
    outcome, store = run(lab, lambda: stamp(T0))
    assert outcome['status'] == 'error' and outcome['error']['code'] == 'unreachable'
    assert 'since' not in outcome and store.get('main-host')['last_contact'] is None
    assert store.get('main-host')['first_seen'] == stamp(T0)


def test_auth_failure_first_starts_the_offline_clock(lab):
    # The grace period counts from the first attempt, even when that attempt failed on auth.
    lab.add_host('main-host', '10.0.0.10', modes=['fail:Permission denied (publickey).', 'unreachable'])
    run(lab, lambda: stamp(T0))
    outcome, _ = run(lab, lambda: stamp(T0 + timedelta(days=7, seconds=1)))
    assert outcome['status'] == 'error' and outcome['error']['code'] == 'offline_expired'
    assert outcome['since'] == stamp(T0)


def test_hung_receiver_is_unhealthy_not_offline(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['sleep'])
    outcome, store = run(lab, lambda: stamp(T0), timeout=2)
    assert outcome['status'] == 'error' and outcome['error']['code'] == 'unreachable'
    assert store.get('main-host')['first_seen'] == stamp(T0)


class ContactFailsStore(FileStore):
    def record_contact(self, host, reached, expected=None):
        if not reached:
            raise HubError('store write failed')
        return super().record_contact(host, reached, expected)


def test_record_contact_failure_while_offline_stays_per_host(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['unreachable'])
    lab.add_host('main-host', '10.0.0.10')
    results, _ = run_all(lab, lambda: stamp(T0), store_class=ContactFailsStore)
    by_host = {r['host']: r for r in results}
    assert by_host['broken-host']['status'] == 'error'
    assert by_host['broken-host']['error']['code'] == 'store_error'
    assert by_host['main-host']['status'] == 'applied'



def test_record_contact_failure_after_auth_failure_keeps_the_host_error(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['fail:Permission denied (publickey).'])
    lab.add_host('main-host', '10.0.0.10')
    results, _ = run_all(lab, lambda: stamp(T0), store_class=ContactFailsStore)
    by_host = {r['host']: r for r in results}
    assert by_host['broken-host']['error']['code'] == 'unreachable'
    assert 'recording contact failed' in by_host['broken-host']['error']['message']
    assert by_host['main-host']['status'] == 'applied'


def test_failure_after_preflight_still_records_the_contact(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['normal', 'fail:apply blew up'])
    outcome, store = run(lab, lambda: stamp(T0))
    assert outcome['status'] == 'rejected'
    state = store.get('main-host')
    assert state['first_seen'] == stamp(T0) and state['last_contact'] == stamp(T0)

@pytest.mark.parametrize('message', [
    'No route to host', 'Could not resolve hostname x.example.invalid', 'Network is unreachable',
    'Connection timed out'])
def test_other_connect_failures_are_offline(lab, message):
    lab.add_host('main-host', '10.0.0.10', modes=['fail:connect to host: ' + message])
    assert run(lab, lambda: stamp(T0))[0]['status'] == 'offline'


def test_signature_reject_is_an_error_not_offline(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['reject'])
    outcome, store = run(lab, lambda: stamp(T0))
    assert outcome['status'] == 'error' and outcome['error']['code'] == 'preflight_rejected'
    state = store.get('main-host')
    assert state['first_seen'] == stamp(T0) and state['last_contact'] is None


def test_offline_leaves_target_and_applied_alone(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['unreachable'])
    _, store = run(lab, lambda: stamp(T0))
    state = store.get('main-host')
    assert state['target'] is None and state['applied'] is None and len(lab.calls()) == 1


# --- CLI health ----------------------------------------------------------------------------------

def test_reconcile_cli_offline_exits_zero_within_threshold(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['unreachable'])
    proc, results = lab.reconcile()
    assert proc.returncode == 0 and results['main-host']['status'] == 'offline'


def test_reconcile_cli_expired_exits_one(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['unreachable'])
    FileStore(lab.store_dir, clock=lambda: stamp(T0)).record_contact('main-host', reached=False)
    proc, results = lab.reconcile('--offline-days', '0.5')
    assert proc.returncode == 1 and results['main-host']['error']['code'] == 'offline_expired'


@pytest.mark.parametrize('value', ['0', '-1', 'nan'])
def test_reconcile_cli_rejects_bad_offline_days(lab, value):
    lab.add_host('main-host', '10.0.0.10')
    proc, _ = lab.reconcile('--offline-days', value)
    assert proc.returncode != 0 and 'offline' in proc.stderr


def test_reconcile_cli_bad_offline_days_env_is_a_usage_error(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.base_env = {**lab.base_env, 'KSTACK_HUB_OFFLINE_DAYS': 'soon'}
    proc, _ = lab.reconcile()
    assert proc.returncode == 2 and 'offline-days' in proc.stderr and 'Traceback' not in proc.stderr


def test_serve_once_offline_is_healthy(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['unreachable'])
    proc = subprocess.run(serve_argv(lab, '--once'), capture_output=True, text=True, env=lab.env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.splitlines()]
    assert {r['status'] for r in lines if 'host' in r} == {'offline'}
    assert lines[-1] == {'event': 'cycle_end', 'healthy': True}


def test_serve_once_expired_is_unhealthy(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['unreachable'])
    FileStore(lab.store_dir, clock=lambda: stamp(T0)).record_contact('broken-host', reached=False)
    proc = subprocess.run(serve_argv(lab, '--once'), capture_output=True, text=True, env=lab.env, timeout=60)
    assert proc.returncode == 1
    assert any(json.loads(line).get('error', {}).get('code') == 'offline_expired'
               for line in proc.stdout.splitlines())


@pytest.mark.parametrize('status,code', [('offline', 0), ('applied', 0), ('in_sync', 0), ('error', 1)])
def test_serve_cycle_health_by_status(status, code):
    def fn(store, inventory, ctx, only=None):
        yield {'host': only, 'status': status}
    assert serve_run(Store(['main-host']), fn)[0] == code
