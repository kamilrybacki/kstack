"""Liveness heartbeat for kstack-hub serve.

serve touches the heartbeat file at the end of every cycle, whatever the cycle's outcome: the file
says the loop is alive, not that the hosts are healthy. `kstack-hub heartbeat-check --max-age N`
turns the file's age into an exit code for a Kubernetes exec probe. Stdlib only.
"""
import os
import time


def beat(path):
    """Create `path` or set its modification time to now. The parent directory must exist."""
    with open(path, 'a', encoding='utf-8'):
        pass
    os.utime(path, None)


def fresh(path, max_age, now=None):
    """True when `path` exists and was modified less than `max_age` seconds ago."""
    try:
        modified = os.stat(path).st_mtime
    except FileNotFoundError:
        return False
    return (time.time() if now is None else now) - modified < max_age


__all__ = ['beat', 'fresh']
