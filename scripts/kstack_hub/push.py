r"""SSH push of one signed envelope to one inventory host, and classification of the reply.

The hub runs `ssh` (resolved from PATH) with a fixed option list and no remote command: the
receiver's authorized_keys entry forces `kstack-apply`. The host key is pinned through a temporary
known_hosts file built from the inventory.

Windows hosts: the Windows OpenSSH default shell is cmd.exe, so there is still no remote command; the
forced `command="...kstack-apply.cmd",restrict` entry lives in
C:\ProgramData\ssh\administrators_authorized_keys for administrators (ACL SYSTEM and Administrators
only) or %USERPROFILE%\.ssh\authorized_keys otherwise. See kstack_apply/PROTOCOL.md, "Windows hosts".

The client key is passed by path and never read here. The envelope goes to ssh's stdin and is never logged.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading

from . import HubError
from .inventory import known_hosts_lines

DEFAULT_TIMEOUT = 120
# A push that carries plugin steps outlasts the receiver's plugin time budget (kstack_apply.plugins.TOTAL_BUDGET).
DEFAULT_PLUGINS_TIMEOUT = 900
MAX_STDOUT = 1 << 20
MAX_STDERR = 4096
CHUNK = 65536


@dataclass(frozen=True)
class PushResult:
    reply: dict | None
    transport: str | None  # None when a JSON reply was read; else timeout, oversize or no_json
    stderr: str
    returncode: int | None


MAX_CONNECT_TIMEOUT = 10


def connect_timeout(timeout):
    """ssh's ConnectTimeout in seconds, always inside the push `timeout`. A host that never answers must
    fail in ssh's connect phase (exit 255, 'Connection timed out': offline), not run into the outer
    subprocess timeout, which is never offline. Half the budget leaves the rest for a slow handshake."""
    return min(MAX_CONNECT_TIMEOUT, max(1, int(timeout) // 2))


def ssh_argv(entry, key_path, known_path, timeout=DEFAULT_TIMEOUT):
    return ['ssh', '-F', 'none', '-T', '-a', '-x', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', f'UserKnownHostsFile={known_path}', '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'IdentitiesOnly=yes', '-o', 'ForwardAgent=no', '-o', f'ConnectTimeout={connect_timeout(timeout)}',
            '-i', str(key_path), '-p', str(entry['port']), '--', f"{entry['user']}@{entry['address']}"]


def _feed(stream, payload):
    try:
        stream.write(payload)
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            stream.close()
        except (BrokenPipeError, OSError):
            pass


def _drain(stream, limit, sink, on_overflow=None):
    total = 0
    while True:
        chunk = stream.read1(CHUNK) if hasattr(stream, 'read1') else stream.read(CHUNK)
        if not chunk:
            return
        total += len(chunk)
        if total > limit:
            sink['overflow'] = True
            keep = limit - (total - len(chunk))
            if keep > 0:
                sink['data'].append(chunk[:keep])
            if on_overflow:
                on_overflow()
                return
            continue
        sink['data'].append(chunk)


def _kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _parse(stdout):
    try:
        reply = json.loads(stdout.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(reply, dict) or not isinstance(reply.get('ok'), bool):
        return None
    return reply


def _stderr_text(sink):
    text = b''.join(sink['data']).decode('utf-8', 'replace')
    text = ''.join(c if c in '\n\t' or c.isprintable() else '?' for c in text)
    return text + ('\n[stderr truncated]' if sink['overflow'] else '')


def push(entry, payload, key_path, env=None, timeout=DEFAULT_TIMEOUT):
    """Send `payload` to the host and return a PushResult. Never raises for remote failures."""
    if not key_path:
        raise HubError('an SSH key is required (--ssh-key or KSTACK_HUB_SSH_KEY)')
    if not Path(key_path).is_file():
        raise HubError('the SSH key path does not name a file')
    env = dict(os.environ if env is None else env)
    ssh = shutil.which('ssh', path=env.get('PATH', os.defpath))
    if ssh is None:
        raise HubError('ssh was not found on PATH')
    with tempfile.TemporaryDirectory(prefix='kstack-hub-ssh-') as tmp:
        known = Path(tmp) / 'known_hosts'
        known.write_text(''.join(line + '\n' for line in known_hosts_lines(entry)), encoding='utf-8')
        argv = ssh_argv(entry, key_path, known, timeout)
        try:
            proc = subprocess.Popen([ssh] + argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, start_new_session=True)
        except OSError as exc:
            raise HubError('could not start ssh') from exc
        out = {'data': [], 'overflow': False}
        err = {'data': [], 'overflow': False}
        threads = [threading.Thread(target=_feed, args=(proc.stdin, payload), daemon=True),
                   threading.Thread(target=_drain, args=(proc.stdout, MAX_STDOUT, out, lambda: _kill(proc)),
                                    daemon=True),
                   threading.Thread(target=_drain, args=(proc.stderr, MAX_STDERR, err), daemon=True)]
        for thread in threads:
            thread.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(proc)
            proc.wait()
        # The process group may hold the pipes open after ssh exits; bound the drain as well.
        for thread in threads:
            thread.join(timeout=5)
        if any(thread.is_alive() for thread in threads):
            _kill(proc)
            for thread in threads:
                thread.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            stream.close()
    stderr = _stderr_text(err)
    if timed_out:
        return PushResult(None, 'timeout', stderr, proc.returncode)
    if out['overflow']:
        return PushResult(None, 'oversize', stderr, proc.returncode)
    reply = _parse(b''.join(out['data']))
    return PushResult(reply, None if reply is not None else 'no_json', stderr, proc.returncode)


# ssh exits 255 for connect and auth failures alike, so the kind is read from stderr. Auth and
# host-key failures win: they need an operator, so they never count as a host that is merely away.
AUTH_FAILURES = ('Permission denied', 'Host key verification failed', 'REMOTE HOST IDENTIFICATION HAS CHANGED')
CONNECT_FAILURES = ('No route to host', 'Connection refused', 'Could not resolve hostname',
                    'Network is unreachable', 'Connection timed out')


def classify_transport(result):
    """'offline' for a connect-level failure (the host is away), else None (auth, host key, or any
    failure that is not clearly a missing network path: those stay errors).

    Only ssh's own connect phase counts: it exits 255 with a connect marker (ConnectTimeout gives
    'Connection timed out'). The outer push timeout is never offline: it also fires on a receiver
    that connected and authenticated, then hung, and that receiver is failing, not away. That is why
    ssh_argv keeps ConnectTimeout below the push timeout, so a dead host never reaches the outer one."""
    if result.reply is not None or result.transport == 'timeout' or result.returncode != 255:
        return None
    if any(marker in result.stderr for marker in AUTH_FAILURES):
        return None
    if any(marker in result.stderr for marker in CONNECT_FAILURES):
        return 'offline'
    return None


def classify(result, host_id, generation, digest):
    """applied: the reply confirms this generation and digest. rejected: a definite ok:false with an
    error code (nothing was applied). unknown: anything else, which needs a status probe."""
    reply = result.reply
    if reply is None:
        return 'unknown'
    if reply['ok'] is False:
        error = reply.get('error')
        return 'rejected' if isinstance(error, dict) and isinstance(error.get('code'), str) else 'unknown'
    if reply.get('host') != host_id:
        return 'unknown'
    if reply.get('generation') == generation and reply.get('digest') == digest:
        return 'applied'
    return 'unknown'
