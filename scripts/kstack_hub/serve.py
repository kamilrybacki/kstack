"""kstack-hub serve: reconcile every subscription, then wait `interval` seconds, until stopped.

Each cycle reloads the inventory and builds a fresh context (a new issued_at), then reconciles the
stored subscriptions one host at a time. A failing host, inventory or store is reported as one JSON
line and never ends the loop. With a heartbeat path, every cycle ends by touching that file, even
a cycle where every host or the inventory failed; a failed touch is reported and the loop goes on.
A stop request (SIGTERM or SIGINT in the CLI) lets the current host
finish, then the loop returns. Records carry statuses, codes and messages only: exception details
are reduced to the exception type unless they are a HubError, whose messages hold no key material.
"""
import threading

from . import HubError
from .heartbeat import beat
from .reconcile import HEALTHY_STATUSES, reconcile as run_reconcile


def _error(exc):
    if isinstance(exc, HubError):
        return {'code': 'hub_error', 'message': str(exc)[:500]}
    return {'code': 'internal_error', 'message': type(exc).__name__}


def _cycle(store, load_inventory, make_ctx, stop, emit, reconcile_fn):
    """Run one cycle. Returns True when every host and the cycle itself succeeded."""
    try:
        inventory = load_inventory()
        ctx = make_ctx()
        hosts = store.list()
    except Exception as exc:   # noqa: BLE001 - reported, the loop goes on
        emit({'event': 'cycle_error', 'error': _error(exc)})
        return False
    healthy = True
    for host_id in hosts:
        if stop.is_set():
            break
        try:
            results = list(reconcile_fn(store, inventory, ctx, only=host_id))
        except Exception as exc:   # noqa: BLE001 - one host never stops the others
            results = [{'host': host_id, 'status': 'error', 'error': _error(exc)}]
        for result in results:
            healthy = healthy and result['status'] in HEALTHY_STATUSES
            emit(result)
    return healthy


def _beat(path, emit):
    try:
        beat(path)
    except OSError as exc:   # a liveness file never stops the loop; a stale one fails the probe
        emit({'event': 'heartbeat_error', 'error': {'code': 'heartbeat_error', 'message': type(exc).__name__}})


def run(store, load_inventory, make_ctx, interval, once=False, stop=None, emit=print,
        reconcile_fn=run_reconcile, heartbeat=None):
    """Loop until `stop` is set (returns 0), or run one cycle with once=True (0 when all succeeded, else 1)."""
    stop = stop or threading.Event()
    while True:
        healthy = _cycle(store, load_inventory, make_ctx, stop, emit, reconcile_fn)
        if heartbeat:
            _beat(heartbeat, emit)
        emit({'event': 'cycle_end', 'healthy': healthy})
        if once:
            return 0 if healthy else 1
        if stop.wait(interval):
            return 0


__all__ = ['run']
