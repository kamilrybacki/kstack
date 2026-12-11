"""Filesystem behaviour that only Windows exercises: O_BINARY, read-only attributes and
mode-agnostic fingerprint comparison. No win32 skip: on Linux the O_BINARY and chmod
parts pass trivially, while the injectable windows=True paths go RED until fixed."""
import hashlib
import os
from pathlib import Path
import stat
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import fsretry, safefs, storage  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import kstack_env  # noqa: E402

OBINARY = getattr(os, 'O_BINARY', 0)


def _capture_open_flags(monkeypatch):
    real_open = os.open
    seen = []

    def fake_open(path, flags, *args, **kwargs):
        seen.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, 'open', fake_open)
    return seen


def test_leaf_open_flags_request_binary_mode(monkeypatch, tmp_path):
    target = tmp_path / 'file'
    target.write_bytes(b'x')
    seen = _capture_open_flags(monkeypatch)
    with safefs.open_regular(target):
        pass
    assert seen, 'no os.open happened'
    assert all((flags & OBINARY) == OBINARY for flags in seen)


def test_lock_open_flags_request_binary_mode(monkeypatch, tmp_path):
    state = tmp_path / 'state'
    state.mkdir()
    seen = _capture_open_flags(monkeypatch)
    with storage.ApplyLock(state, windows=True):
        pass
    assert seen, 'no os.open happened'
    assert all((flags & OBINARY) == OBINARY for flags in seen)


def test_claim_lock_open_flags_request_binary_mode(monkeypatch, tmp_path):
    state = tmp_path / 'state'
    state.mkdir()
    seen = _capture_open_flags(monkeypatch)
    with storage.claim_lock(state):
        pass
    assert seen, 'no os.open happened'
    assert all((flags & OBINARY) == OBINARY for flags in seen)


def test_atomic_write_round_trips_crlf_bytes(tmp_path):
    target = tmp_path / 'crlf.txt'
    payload = b'a\r\nb\n'
    storage.atomic_write(target, payload)
    assert safefs.read_bytes(target) == payload


def test_writable_mode_sets_write_bit_for_windows():
    mode = storage._mode_for_chmod(0o400, windows=True)
    assert mode & stat.S_IWRITE
    assert storage._mode_for_chmod(0o400, windows=False) == 0o400
    assert storage._mode_for_chmod(0o600, windows=True) == 0o600


def test_fsretry_rmtree_clears_readonly_before_retry(tmp_path):
    assert hasattr(fsretry, 'clear_readonly_and_retry')
    target = tmp_path / 'locked.txt'
    target.write_bytes(b'x')
    os.chmod(target, 0o444)
    fsretry.clear_readonly_and_retry(os.unlink, str(target))
    assert not target.exists()


def test_fsretry_rmtree_chmods_with_write_bit(tmp_path, monkeypatch):
    target = tmp_path / 'locked.txt'
    target.write_bytes(b'x')
    seen = []
    real_chmod = os.chmod

    def fake_chmod(path, mode):
        seen.append(mode)
        return real_chmod(path, mode)

    monkeypatch.setattr(fsretry.os, 'chmod', fake_chmod)
    fsretry.clear_readonly_and_retry(os.unlink, str(target))
    assert seen and all(mode & stat.S_IWRITE for mode in seen)


def test_undo_record_ignores_mode_difference_on_windows(tmp_path):
    state = tmp_path / 'state'
    (state / 'backups').mkdir(parents=True)
    (state / 'backups' / '0').write_bytes(b'x')
    target = tmp_path / 'target'
    target.write_bytes(b'x')
    target.chmod(0o644)
    digest = hashlib.sha256(b'x').hexdigest()
    record = {
        'id': 'a' * 32,
        'op': 'apply',
        'generation': 1,
        'before_current': None,
        'ops': [{
            'path': str(target),
            'action': 'file',
            'before': {'kind': 'file', 'backup': 'backups/0', 'mode': 0o600},
            'after': {'kind': 'file', 'digest': digest, 'mode': 0o600},
        }],
    }
    storage.undo_record(state, record, windows=True)
    assert target.read_bytes() == b'x'
    if os.name == 'nt':  # chmod only toggles read-only; it must stay writable
        assert target.stat().st_mode & stat.S_IWRITE
    else:
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_undo_record_still_rejects_mode_difference_on_posix(tmp_path):
    state = tmp_path / 'state'
    (state / 'backups').mkdir(parents=True)
    (state / 'backups' / '0').write_bytes(b'x')
    target = tmp_path / 'target'
    target.write_bytes(b'x')
    target.chmod(0o644)
    digest = hashlib.sha256(b'x').hexdigest()
    record = {
        'id': 'a' * 32,
        'op': 'apply',
        'generation': 1,
        'before_current': None,
        'ops': [{
            'path': str(target),
            'action': 'file',
            'before': {'kind': 'file', 'backup': 'backups/0', 'mode': 0o600},
            'after': {'kind': 'file', 'digest': digest, 'mode': 0o600},
        }],
    }
    with pytest.raises(ProtocolError):
        storage.undo_record(state, record, windows=False)


def test_kstack_env_reads_non_ascii_utf8(tmp_path):
    path = tmp_path / 'env'
    path.write_text('KSTACK_MAIN_HOST=h\u00e9llo.example.invalid\n', encoding='utf-8')
    values = kstack_env.load_file(path)
    assert values['KSTACK_MAIN_HOST'] == 'h\u00e9llo.example.invalid'


def test_lock_write_failure_closes_fd_and_removes_half_written_lockfile(monkeypatch, tmp_path):
    state = tmp_path / 'state'
    state.mkdir()
    real_open, real_close, real_write = os.open, os.close, os.write
    lock_fds, closed = [], []

    def spy_open(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if Path(path).name == 'apply.lock':
            lock_fds.append(fd)
        return fd

    def failing_write(fd, data):
        if fd in lock_fds:
            raise OSError(28, 'No space left on device')
        return real_write(fd, data)

    def spy_close(fd):
        closed.append(fd)
        return real_close(fd)

    monkeypatch.setattr(os, 'open', spy_open)
    monkeypatch.setattr(os, 'write', failing_write)
    monkeypatch.setattr(os, 'close', spy_close)
    with pytest.raises(OSError):
        with storage.ApplyLock(state, windows=True):
            pytest.fail('must not acquire')
    assert lock_fds and set(lock_fds) <= set(closed)
    assert not (state / 'apply.lock').exists()
    monkeypatch.undo()
    with storage.ApplyLock(state, windows=True):
        pass


def test_windows_lock_release_unlinks_under_the_claim_guard(monkeypatch, tmp_path):
    state = tmp_path / 'state'
    state.mkdir()
    held = []
    real_claim, real_unlink = storage.claim_lock, fsretry.unlink

    import contextlib

    @contextlib.contextmanager
    def tracking_claim(path):
        with real_claim(path):
            held.append(True)
            try:
                yield
            finally:
                held.pop()

    unlinks = []

    def spy_unlink(path, *args, **kwargs):
        unlinks.append((Path(path).name, bool(held)))
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(storage, 'claim_lock', tracking_claim)
    monkeypatch.setattr(fsretry, 'unlink', spy_unlink)
    with storage.ApplyLock(state, windows=True):
        pass
    assert ('apply.lock', True) in unlinks
    assert not (state / 'apply.lock').exists()
