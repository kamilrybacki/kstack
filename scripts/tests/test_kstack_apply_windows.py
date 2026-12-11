"""Windows path semantics, ssh-keygen lookup and sharing-violation retries, testable on any OS."""
import io
import os
from pathlib import Path
import sys
import tarfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import protocol  # noqa: E402
from kstack_apply.protocol import UnsafeTar, safe_name, validate_tar  # noqa: E402

UNSAFE_NAMES = [
    'a\\b', 'C:\\x', 'C:x', '\\\\?\\C:\\x', '\\\\server\\share\\x', '/abs', '../x', 'dir/../x',
    'dir/file:stream', 'dir/file:stream:$DATA',
    'CON', 'con', 'dir/NUL', 'dir/nul.txt', 'dir/aux.tar.gz', 'PRN', 'COM1', 'dir/com9.txt', 'LPT1',
    'dir/lpt9.log', 'CONIN$', 'CONOUT$', 'dir/COM\u00b9',
    'dir/name.', 'dir/name ', 'dir /x', 'dir./x', 'dir/x.txt.', 'dir/x.txt ',
]
SAFE_NAMES = ['dir/file.txt', 'dir with space/file name.txt', 'dir/\u00fc\u00f1\u00ed.txt', 'dir/\u30b3\u30f3.txt',
              'console.txt', 'COM10', 'communicate', 'nullable.txt', 'dir/.config', '.', 'a.b/c']


@pytest.mark.parametrize('name', UNSAFE_NAMES)
def test_safe_name_rejects_windows_hazards(name):
    with pytest.raises(UnsafeTar):
        safe_name(name, windows=True)


@pytest.mark.parametrize('name', SAFE_NAMES)
def test_safe_name_accepts_ordinary_names(name):
    assert safe_name(name, windows=True) == name


@pytest.mark.parametrize('name', ['a\\b', 'C:x', 'dir/file:stream', '/abs', '../x'])
def test_safe_name_always_rejects_separators_and_drives(name):
    with pytest.raises(UnsafeTar):
        safe_name(name, windows=False)


def _tar(members):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        for name, kind, payload in members:
            info = tarfile.TarInfo(name)
            if kind == 'sym':
                info.type, info.linkname = tarfile.SYMTYPE, payload
            elif kind == 'hard':
                info.type, info.linkname = tarfile.LNKTYPE, payload
            else:
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
                continue
            archive.addfile(info)
    return stream.getvalue()


@pytest.mark.parametrize('kind', ['sym', 'hard'])
def test_windows_tar_refuses_links(kind):
    data = _tar([('real', 'file', b'x'), ('link', kind, 'real')])
    assert 'link' in validate_tar(data, windows=False)
    with pytest.raises(UnsafeTar):
        validate_tar(data, windows=True)


def test_windows_tar_applies_name_rules():
    with pytest.raises(UnsafeTar):
        validate_tar(_tar([('dir/CON.txt', 'file', b'x')]), windows=True)
    assert 'dir/CON.txt' in validate_tar(_tar([('dir/CON.txt', 'file', b'x')]), windows=False)


def test_ssh_keygen_location():
    env = {'SystemRoot': 'C:\\Windows'}
    assert protocol.ssh_keygen_path(windows=True, environ=env) == 'C:\\Windows\\System32\\OpenSSH\\ssh-keygen.exe'
    assert protocol.ssh_keygen_path(windows=False, environ=env) == 'ssh-keygen'
    with pytest.raises(protocol.ProtocolError):
        protocol.ssh_keygen_path(windows=True, environ={})
    with pytest.raises(protocol.ProtocolError):
        protocol.ssh_keygen_path(windows=True, environ={'SystemRoot': 'relative'})


def test_verify_uses_explicit_executable(monkeypatch, tmp_path):
    seen = []

    class Done:
        returncode = 0

    monkeypatch.setattr(protocol.subprocess, 'run', lambda argv, **kw: seen.append(argv) or Done())
    monkeypatch.setattr(protocol, 'ssh_keygen_path', lambda **kw: 'C:\\Windows\\System32\\OpenSSH\\ssh-keygen.exe')
    protocol.verify(b'raw', b'sig', tmp_path / 'allowed')
    assert seen[0][0].endswith('ssh-keygen.exe')


def test_missing_ssh_keygen_is_a_protocol_error(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise FileNotFoundError('nope')
    monkeypatch.setattr(protocol.subprocess, 'run', boom)
    with pytest.raises(protocol.ProtocolError):
        protocol.verify(b'raw', b'sig', tmp_path / 'allowed')


# sharing violations

class Locked(OSError):
    def __init__(self, winerror=32):
        super().__init__(13, 'locked')
        self.winerror = winerror


@pytest.fixture
def sleeps(monkeypatch):
    from kstack_apply import fsretry
    recorded = []
    monkeypatch.setattr(fsretry, 'SLEEP', recorded.append)
    return recorded


@pytest.mark.parametrize('code', [5, 32, 33])
def test_retry_recovers_after_transient_lock(sleeps, code):
    from kstack_apply import fsretry
    calls = []

    def flaky(value):
        calls.append(value)
        if len(calls) < 3:
            raise Locked(code)
        return value * 2
    assert fsretry.call(flaky, 4) == 8
    assert len(calls) == 3 and len(sleeps) == 2 and sleeps == sorted(sleeps)


def test_retry_is_bounded_and_raises_original(sleeps):
    from kstack_apply import fsretry

    def always():
        raise Locked(32)
    with pytest.raises(Locked):
        fsretry.call(always)
    assert len(sleeps) == len(fsretry.DELAYS) and sum(sleeps) <= 5


def test_retry_ignores_other_errors(sleeps):
    from kstack_apply import fsretry

    def missing():
        raise FileNotFoundError('x')
    with pytest.raises(FileNotFoundError):
        fsretry.call(missing)
    assert sleeps == []


def test_retry_helpers_wrap_os_calls(sleeps, tmp_path, monkeypatch):
    from kstack_apply import fsretry
    source, target = tmp_path / 'a', tmp_path / 'b'
    source.write_text('x')
    real, state = os.replace, {'n': 0}

    def flaky(src, dst, **kwargs):
        state['n'] += 1
        if state['n'] == 1:
            raise Locked(5)
        return real(src, dst, **kwargs)
    monkeypatch.setattr(os, 'replace', flaky)
    fsretry.replace(source, target)
    assert target.read_text() == 'x' and len(sleeps) == 1
    fsretry.unlink(target)
    fsretry.unlink(target, missing_ok=True)
    assert not target.exists()


def test_locked_replace_fails_transaction_with_rollback(sleeps, tmp_path, monkeypatch):
    from kstack_apply import storage
    state = tmp_path / 'apply'
    home = tmp_path / 'home'
    first, second = home / 'first', home / 'second'
    header = {'op': 'apply', 'generation': 1, 'digest': 'sha256:' + 'c' * 64}
    operations = [{'path': first, 'action': 'write', 'content': b'one', 'mode': 0o600},
                  {'path': second, 'action': 'write', 'content': b'two', 'mode': 0o600}]
    real = os.replace

    def locked(src, dst, **kwargs):
        if Path(str(dst)).name == 'second':
            raise Locked(32)
        return real(src, dst, **kwargs)
    monkeypatch.setattr(os, 'replace', locked)
    transaction = storage.Transaction(state, header, operations)
    with pytest.raises(OSError):
        transaction.apply()
    assert sleeps
    assert not first.exists() and not second.exists()
    assert transaction.record['id'] not in storage.journal_ids(state)
    assert not (state / 'current').exists()


def test_windows_tar_refuses_case_insensitive_duplicates():
    data = _tar([('files/Foo.md', 'file', b'a'), ('files/foo.md', 'file', b'b')])
    with pytest.raises(UnsafeTar):
        validate_tar(data, windows=True)


def test_posix_tar_keeps_case_distinct_members():
    data = _tar([('files/Foo.md', 'file', b'a'), ('files/foo.md', 'file', b'b')])
    assert set(validate_tar(data, windows=False)) == {'files/Foo.md', 'files/foo.md'}


def test_windows_fingerprints_ignore_mode_bits():
    from kstack_apply import storage
    a = {'kind': 'file', 'digest': 'd', 'mode': 0o644}
    b = {'kind': 'file', 'digest': 'd', 'mode': 0o666}
    assert storage.same(a, b, windows=True)
    assert not storage.same(a, b, windows=False)
    assert not storage.same(a, {'kind': 'file', 'digest': 'e', 'mode': 0o644}, windows=True)
    assert not storage.same(a, None, windows=True)


@pytest.mark.parametrize('root', [
    '\\\\attacker\\share\\Windows', '//attacker/share/Windows', '\\\\?\\C:\\Windows', '\\\\.\\C:\\Windows',
    'C:Windows', 'C:\\Windows\\..\\Temp', 'C:\\..\\Windows', '\\Windows', 'C:', 'C:\\',
])
def test_ssh_keygen_path_rejects_untrusted_system_root(root):
    with pytest.raises(protocol.ProtocolError):
        protocol.ssh_keygen_path(windows=True, environ={'SystemRoot': root})
    with pytest.raises(protocol.ProtocolError):
        protocol.ssh_keygen_path(windows=True, environ={'windir': root})


def test_ssh_keygen_path_trusts_the_system_directory_over_the_environment():
    env = {'SystemRoot': 'D:\\Spoofed'}
    path = protocol.ssh_keygen_path(windows=True, environ=env, system_directory=lambda: 'C:\\Windows\\System32')
    assert path == 'C:\\Windows\\System32\\OpenSSH\\ssh-keygen.exe'


@pytest.mark.parametrize('system_directory', ['\\\\srv\\share\\System32', 'System32', 'C:\\Windows\\..\\System32'])
def test_ssh_keygen_path_validates_the_system_directory_too(system_directory):
    with pytest.raises(protocol.ProtocolError):
        protocol.ssh_keygen_path(windows=True, environ={'SystemRoot': 'C:\\Windows'},
                                 system_directory=lambda: system_directory)


def test_ssh_keygen_path_falls_back_to_the_environment_when_the_api_is_unavailable():
    assert protocol.ssh_keygen_path(windows=True, environ={'SystemRoot': 'C:\\Windows'},
                                    system_directory=lambda: None) == \
        'C:\\Windows\\System32\\OpenSSH\\ssh-keygen.exe'
