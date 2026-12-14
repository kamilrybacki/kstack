"""Atomic storage primitives and crash-recoverable before-state transactions."""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import errno
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import uuid

from .protocol import ProtocolError
# Directory-descriptor primitives live in safefs and are shared with core; re-exported here.
from .safefs import (NOFOLLOW, _DIRECTORY, ancestor_error, lstat_leaf, open_child, parent_fd, read_leaf)  # noqa: E402,F401
from . import safefs  # noqa: E402
from . import fsretry  # noqa: E402


def _mode_for_chmod(mode, *, windows=None):
    """Windows has no POSIX mode bits: chmod only toggles the read-only attribute. Keep the
    write bit set so a file or directory is never left FILE_ATTRIBUTE_READONLY."""
    windows = os.name == 'nt' if windows is None else windows
    return mode | stat.S_IWRITE if windows else mode


def remove(path):
    """Unlink a leaf (no-follow); a missing leaf or missing ancestor is not an error."""
    if not NOFOLLOW:
        fsretry.unlink(path, missing_ok=True)
        return
    try:
        with parent_fd(path) as (fd, name):
            with contextlib.suppress(FileNotFoundError):
                fsretry.unlink(name, dir_fd=fd)
    except FileNotFoundError:
        pass


def atomic_write(path, content, *, mode=0o600):
    path = Path(path)
    if NOFOLLOW:
        return atomic_write_fd(path, content, mode)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.tmp-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, _mode_for_chmod(mode))
        fsretry.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            fsretry.unlink(temporary)


def atomic_write_fd(path, content, mode):
    with parent_fd(path, create=True) as (directory, name):
        temporary = '.' + name + '.tmp-' + uuid.uuid4().hex
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0),
                         0o600, dir_fd=directory)
        try:
            with os.fdopen(handle, 'wb') as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
                os.fchmod(output.fileno(), _mode_for_chmod(mode))
            fsretry.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            with contextlib.suppress(FileNotFoundError):
                fsretry.unlink(temporary, dir_fd=directory)


def write_json(path, value):
    atomic_write(path, json.dumps(value, separators=(',', ':'), ensure_ascii=True).encode())


def read_json(path, default=None):
    try:
        return json.loads(safefs.read_text(path))
    except FileNotFoundError:
        return default


def release_name(digest):
    # ':' is not a valid Windows filename character.
    return digest.replace(':', '-')


def set_pointer(path, digest, *, windows=None):
    windows = os.name == 'nt' if windows is None else windows
    path = Path(path)
    if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest)):
        raise ProtocolError('invalid current pointer digest')
    if digest is None:
        safefs.remove_tree(path)
    elif windows:
        atomic_write(path, (digest + '\n').encode())
    else:
        replace_symlink(path, 'releases/' + release_name(digest))


def read_pointer(path, *, windows=None):
    windows = os.name == 'nt' if windows is None else windows
    try:
        if windows:
            if safefs.is_symlink(Path(path)):
                raise ProtocolError('invalid Windows current pointer')
            digest = safefs.read_text(path).strip()
            if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
                raise ProtocolError('invalid current pointer digest')
            return digest
        destination = safefs.readlink(path)
        match = re.fullmatch(r'releases/sha256-([0-9a-f]{64})', destination)
        if match is None:
            raise ProtocolError('current pointer must name a local release')
        return 'sha256:' + match[1]
    except FileNotFoundError:
        return None


class Locked(ProtocolError):
    code = 'locked'


def pid_alive(pid):
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87  # access denied is not evidence of death
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class ApplyLock:
    def __init__(self, state, *, windows=None):
        self.path = Path(state) / 'apply.lock'
        self.windows = os.name == 'nt' if windows is None else windows
        self.fd = None
        self.token = uuid.uuid4().hex

    def __enter__(self):
        if self.windows:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with claim_lock(self.path.parent):
                return self.acquire()
        return self.acquire()

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.windows:
            for attempt in range(2):
                try:
                    self.fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
                    self._write_owner()
                    return self
                except FileExistsError:
                    try:
                        old_stat = self.path.stat()
                        old = read_json(self.path)
                        pid = old.get('pid')
                        if type(pid) is not int or pid <= 0 or pid_alive(pid):
                            raise Locked('another receiver holds the lock')
                        if attempt or self.path.stat() != old_stat:
                            raise Locked('lock changed during stale detection')
                        fsretry.unlink(self.path)
                    except (ValueError, AttributeError, OSError):
                        raise Locked('cannot establish that lock is stale') from None
            raise Locked('another receiver holds the lock')
        import fcntl
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(self.fd)
            self.fd = None
            if exc.errno in (errno.EAGAIN, errno.EACCES):
                raise Locked('another receiver holds the lock') from None
            raise
        return self

    def _write_owner(self):
        """Record the owner; a half-written lockfile would be unreclaimable, so undo the create."""
        try:
            os.write(self.fd, json.dumps({'pid': os.getpid(), 'token': self.token}).encode())
            os.fsync(self.fd)
        except BaseException:
            fd, self.fd = self.fd, None
            with contextlib.suppress(OSError):
                os.close(fd)
            with contextlib.suppress(OSError):
                fsretry.unlink(self.path)
            raise

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.windows:
            self._release_windows()

    def _release_windows(self):
        """Check the token and unlink under the claim guard so a reclaimer cannot interleave."""
        for attempt in range(20):
            try:
                with claim_lock(self.path.parent):
                    with contextlib.suppress(OSError, ValueError):
                        if read_json(self.path, {}).get('token') == self.token:
                            fsretry.unlink(self.path)
                    return
            except Locked:
                time.sleep(0.05)
            except OSError:
                return
        # Still contended: the lockfile stays and is reclaimed as stale once this pid is gone.


@contextlib.contextmanager
def claim_lock(state):
    """Serialize O_EXCL acquisition and stale reclaim; crashes release this guard."""
    fd = os.open(Path(state) / 'apply.claim', os.O_RDWR | os.O_CREAT | getattr(os, 'O_BINARY', 0), 0o600)
    try:
        if os.name == 'nt':
            import msvcrt
            if os.fstat(fd).st_size == 0:
                os.write(fd, b'0')
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                raise Locked('another receiver is claiming the lock') from None
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Locked('another receiver is claiming the lock') from None
        yield
    finally:
        os.close(fd)


def fingerprint(path, *, allow_dir=False):
    path = Path(path)
    if NOFOLLOW:
        try:
            with parent_fd(path) as (fd, name):
                info = lstat_leaf(fd, name)
                if info is None:
                    return {'kind': 'missing'}
                if safefs.is_link_info(info):
                    return {'kind': 'symlink', 'target': os.readlink(name, dir_fd=fd)}
                if allow_dir and stat.S_ISDIR(info.st_mode):
                    return {'kind': 'dir', 'mode': stat.S_IMODE(info.st_mode)}
                if not stat.S_ISREG(info.st_mode):
                    raise ProtocolError('refusing non-file target')
                data, mode = read_leaf(fd, name)
                return {'kind': 'file', 'digest': hashlib.sha256(data).hexdigest(), 'mode': mode}
        except FileNotFoundError:
            return {'kind': 'missing'}
    if safefs.is_symlink(path):
        return {'kind': 'symlink', 'target': os.readlink(path)}
    if not path.exists():
        return {'kind': 'missing'}
    if allow_dir and path.is_dir():
        return {'kind': 'dir', 'mode': stat.S_IMODE(path.lstat().st_mode)}
    if not path.is_file():
        raise ProtocolError('refusing non-file target')
    return {'kind': 'file', 'digest': hashlib.sha256(path.read_bytes()).hexdigest(),
            'mode': path.stat().st_mode & 0o777}


WINDOWS = os.name == 'nt'


def same(found, expected, *, windows=None):
    """Compare two fingerprints. Windows has no POSIX mode bits (chmod only toggles read-only),
    so there the mode is left out and kind plus content decide."""
    if expected is None:
        return False
    if WINDOWS if windows is None else windows:
        return {k: v for k, v in found.items() if k != 'mode'} == {k: v for k, v in expected.items() if k != 'mode'}
    return found == expected


def matches(path, expected, *, allow_dir=False):
    return same(fingerprint(path, allow_dir=allow_dir), expected)


def before_fingerprint(before, state):
    if before['kind'] != 'file':
        return before
    content = safefs.read_bytes(Path(state) / before['backup'])
    return {'kind': 'file', 'digest': hashlib.sha256(content).hexdigest(), 'mode': before['mode']}


def snapshot(path, state, backup_dir, index, *, allow_dir=False):
    path = Path(path)
    if allow_dir:
        # Directory ops (rmdir/mkdir) record only kind and mode: there is no content to back up.
        found = fingerprint(path, allow_dir=True)
        if found['kind'] in ('dir', 'missing'):
            return found
        raise ProtocolError('refusing directory operation on non-directory target')
    if NOFOLLOW:
        try:
            with parent_fd(path) as (fd, name):
                info = lstat_leaf(fd, name)
                if info is None:
                    return {'kind': 'missing'}
                if safefs.is_link_info(info):
                    return {'kind': 'symlink', 'target': os.readlink(name, dir_fd=fd)}
                if not stat.S_ISREG(info.st_mode):
                    raise ProtocolError('refusing to replace non-file target')
                data, mode = read_leaf(fd, name)
        except FileNotFoundError:
            return {'kind': 'missing'}
        backup = backup_dir / str(index)
        atomic_write(backup, data, mode=0o600)
        return {'kind': 'file', 'backup': str(backup.relative_to(state)), 'mode': mode}
    if safefs.is_symlink(path):
        return {'kind': 'symlink', 'target': os.readlink(path)}
    if not path.exists():
        return {'kind': 'missing'}
    if not path.is_file():
        raise ProtocolError('refusing to replace non-file target')
    backup = backup_dir / str(index)
    atomic_write(backup, path.read_bytes(), mode=0o600)
    return {'kind': 'file', 'backup': str(backup.relative_to(state)), 'mode': path.stat().st_mode & 0o777}


def make_dir(path, mode):
    """Create a directory (no-follow, parents as needed) or keep an existing one; set its exact mode."""
    path = Path(path)
    if NOFOLLOW:
        with parent_fd(path, create=True) as (fd, name):
            with contextlib.suppress(FileExistsError):
                os.mkdir(name, mode, dir_fd=fd)
            child = open_child(fd, name)
            try:
                os.fchmod(child, _mode_for_chmod(mode))
            finally:
                os.close(child)
            os.fsync(fd)
        return
    if safefs.is_symlink(path):
        raise ProtocolError('refusing symlinked directory target')
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    path.chmod(_mode_for_chmod(mode))


def remove_dir(path):
    """Remove an empty directory (no-follow). A missing one is fine; a non-empty one raises."""
    path = Path(path)
    if NOFOLLOW:
        try:
            with parent_fd(path) as (fd, name):
                info = lstat_leaf(fd, name)
                if info is None:
                    return
                if not stat.S_ISDIR(info.st_mode):
                    raise ProtocolError('refusing to remove non-directory as directory')
                fsretry.rmdir(name, dir_fd=fd)
                os.fsync(fd)
        except FileNotFoundError:
            pass
        return
    if safefs.is_symlink(path) or (path.exists() and not path.is_dir()):
        raise ProtocolError('refusing to remove non-directory as directory')
    with contextlib.suppress(FileNotFoundError):
        fsretry.rmdir(path)


def restore(path, before, state, action=None):
    path = Path(path)
    if before['kind'] == 'dir':
        make_dir(path, before['mode'])
    elif before['kind'] == 'missing' and action == 'mkdir':
        remove_dir(path)
    elif before['kind'] == 'missing':
        remove(path)
    elif before['kind'] == 'symlink':
        replace_symlink(path, before['target'])
    else:
        data = safefs.read_bytes(Path(state) / before['backup'])
        atomic_write(path, data, mode=before['mode'])


def replace_symlink(path, target):
    path = Path(path)
    if NOFOLLOW:
        with parent_fd(path, create=True) as (fd, name):
            temporary = '.' + name + '.tmp-' + uuid.uuid4().hex
            try:
                os.symlink(target, temporary, dir_fd=fd)
                fsretry.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    fsretry.unlink(temporary, dir_fd=fd)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name + '.tmp-' + uuid.uuid4().hex)
    try:
        os.symlink(target, temporary)
        fsretry.replace(temporary, path)
    finally:
        fsretry.unlink(temporary, missing_ok=True)


def generation(state):
    try:
        value = int(safefs.read_text(Path(state) / 'generation'))
        if value < 0:
            raise ValueError()
        return value
    except FileNotFoundError:
        return 0


class Transaction:
    """The provisional record is durable before *any* target or pointer mutation."""
    def __init__(self, state, header, operations, *, windows=None):
        self.state = Path(state)
        self.windows = windows
        self.record = {'id': uuid.uuid4().hex, 'op': header['op'], 'generation': header['generation'],
                       'digest': header['digest'], 'time': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'ops': [],
                       'before_current': read_pointer(self.state / 'current', windows=windows)}
        self.operations = operations
        self.prepared = False

    def prepare(self):
        backups = self.state / 'backups' / self.record['id']
        for index, operation in enumerate(self.operations):
            directory_op = operation['action'] in ('rmdir', 'mkdir')
            before = snapshot(operation['path'], self.state, backups, index, allow_dir=directory_op)
            if operation['action'] in ('delete', 'rmdir'):
                after = {'kind': 'missing'}
            elif operation['action'] == 'mkdir':
                after = {'kind': 'dir', 'mode': operation['mode']}
            elif operation['action'] == 'symlink':
                after = {'kind': 'symlink', 'target': operation['target']}
            else:
                after = {'kind': 'file', 'digest': hashlib.sha256(operation['content']).hexdigest(), 'mode': operation.get('mode', 0o600)}
            saved = {'path': str(operation['path']), 'action': operation['action'], 'before': before, 'after': after}
            if operation['action'] == 'mcp_merge':
                saved['mcp'] = operation['mcp']
            if 'intermediate_content' in operation:
                saved['intermediate'] = {'kind': 'file', 'digest': hashlib.sha256(operation['intermediate_content']).hexdigest(), 'mode': 0o600}
            self.record['ops'].append(saved)
        write_json(self.state / 'pending.json', self.record)
        # Reserve a generation even across interrupted installs and local recovery.
        atomic_write(self.state / 'generation', str(max(generation(self.state), self.record['generation'])).encode())
        self.prepared = True

    def apply(self):
        if not self.prepared:
            self.prepare()
        try:
            for operation in self.operations:
                path = Path(operation['path'])
                if operation['action'] == 'delete':
                    remove(path)
                elif operation['action'] == 'rmdir':
                    remove_dir(path)
                elif operation['action'] == 'mkdir':
                    make_dir(path, operation['mode'])
                elif operation['action'] == 'symlink':
                    replace_symlink(path, operation['target'])
                elif operation['action'] == 'mcp_merge':
                    from . import mcp_apply  # lazy: mcp_apply imports this module
                    mcp_apply.apply_op(operation)
                else:
                    atomic_write(path, operation['content'], mode=operation.get('mode', 0o600))
            set_pointer(self.state / 'current', self.record['digest'], windows=self.windows)
            self.record['status'] = 'committed'
            journal = self.state / 'journal.jsonl'
            try:
                previous = safefs.read_bytes(journal)
            except FileNotFoundError:
                previous = b''
            record = json.dumps(self.record, separators=(',', ':')).encode() + b'\n'
            # The journal append is the one durable commit point (atomic replace).
            atomic_write(journal, previous + record)
        except Exception:
            # An error after the journal replace (for example the directory fsync)
            # leaves the commit visible. Keep pending for settlement; never undo it.
            if self.record['id'] in journal_ids(self.state):
                raise
            # Keep pending if restoration itself fails. Recovery can resume it.
            undo_record(self.state, self.record, windows=self.windows)
            raise
        # Past the commit point nothing may be undone; settle() finishes this after a crash.
        clear_pending(self.state)


def clear_pending(state):
    safefs.remove_tree(Path(state) / 'pending.json')


def _journal_ids_in(fd):
    try:
        text = safefs.read_leaf(fd, 'journal.jsonl')[0].decode()
    except FileNotFoundError:
        return []
    return [json.loads(line)['id'] for line in text.splitlines() if line.strip()]


def settle(state):
    """Drop a pending file whose transaction is already journaled (committed). True if dropped.

    The state directory is opened once with O_DIRECTORY|O_NOFOLLOW; the reads, the sync and the unlink
    all run relative to that descriptor, so a state path swapped for a symlink mid-settle is never followed.
    """
    if not NOFOLLOW:
        pending = read_json(Path(state) / 'pending.json', None)
        if pending is None or pending.get('id') not in journal_ids(state):
            return False
        try:
            safefs.fsync_dir(Path(state))
        except OSError:
            return False
        clear_pending(state)
        return True
    try:
        with safefs.open_dir(state) as fd:
            try:
                pending = json.loads(safefs.read_leaf(fd, 'pending.json')[0].decode())
            except FileNotFoundError:
                return False
            if pending.get('id') not in _journal_ids_in(fd):
                return False
            try:
                os.fsync(fd)
            except OSError:
                return False
            safefs.remove_at(fd, 'pending.json')
            return True
    except FileNotFoundError:
        return False


def undo_record(state, record, *, windows=None):
    # Preflight *all* targets and backups before restoring any of them. A partial
    # transaction may contain either before or after states, never arbitrary edits.
    for operation in record['ops']:
        path = Path(operation['path'])
        for parent in path.parents:
            if safefs.is_symlink(parent) or (parent.exists() and not parent.is_dir()):
                raise ProtocolError('recover conflict: target ancestor changed')
        saved = operation['before']
        if saved['kind'] == 'file':
            backup = Path(saved['backup'])
            if backup.is_absolute() or '..' in backup.parts or not backup.parts or backup.parts[0] != 'backups':
                raise ProtocolError('invalid recovery backup path')
            candidate = Path(state) / backup
            if safefs.is_symlink(candidate) or any(safefs.is_symlink(parent) for parent in candidate.parents):
                raise ProtocolError('symlinked recovery backup')
        if operation.get('action') == 'mcp_merge':
            continue  # a live shared file: restored by re-merging the owned names, never by fingerprint
        before = before_fingerprint(operation['before'], state)
        current = fingerprint(operation['path'], allow_dir=operation.get('action') in ('rmdir', 'mkdir'))
        if not any(same(current, known, windows=windows) for known in (before, operation['after'], operation.get('intermediate'))):
            raise ProtocolError('recover conflict: target changed since transaction')
    for operation in reversed(record['ops']):
        if operation.get('action') == 'mcp_merge':
            from . import mcp_apply
            mcp_apply.undo(state, operation)
            continue
        restore(operation['path'], operation['before'], state, operation.get('action'))
    set_pointer(Path(state) / 'current', record['before_current'], windows=windows)
    high = max(generation(state), record['generation'])
    atomic_write(Path(state) / 'generation', str(high).encode())
    if record['op'] != 'recover':
        write_json(Path(state) / 'recovered.json', {'id': record['id'], 'generation': high})
    else:
        safefs.remove_tree(Path(state) / 'recovered.json')
    safefs.remove_tree(Path(state) / 'pending.json')


def journal_records(state):
    try:
        text = safefs.read_text(Path(state) / 'journal.jsonl')
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def journal_ids(state):
    return [record['id'] for record in journal_records(state)]


def committed_record(state):
    """The journal record that describes the live state: the last one not reverted by a later recover record."""
    live = []
    for record in journal_records(state):
        if record.get('recovers'):
            live = [item for item in live if item['id'] != record['recovers']]
        else:
            live.append(record)
    return live[-1] if live else None


def live_before(state, record_id):
    """The live record that a recover of `record_id` brings back: the live one just before it, or None."""
    live = []
    for record in journal_records(state):
        if record.get('recovers'):
            live = [item for item in live if item['id'] != record['recovers']]
        else:
            if record['id'] == record_id:
                return live[-1] if live else None
            live.append(record)
    return live[-1] if live else None


def last_record(state):
    try:
        text = safefs.read_text(Path(state) / 'journal.jsonl')
    except FileNotFoundError:
        return None
    last = None
    for line in text.splitlines():
        if line.strip():
            last = json.loads(line)
    return last
