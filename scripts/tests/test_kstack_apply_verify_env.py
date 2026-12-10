"""ssh-keygen under a Win32-OpenSSH forced command: inherited fd-state env, timeouts, error visibility."""
import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import __main__ as receiver  # noqa: E402
from kstack_apply import protocol  # noqa: E402

FD_STATE = 'C28FC6F98A2C44ABBBD89D6A3037D0D9_POSIX_FD_STATE'


class Done:
    returncode = 0


def test_verify_drops_inherited_posix_fd_state(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setenv(FD_STATE, '0,1,2')
    monkeypatch.setenv('KEEP_ME', 'yes')
    monkeypatch.setattr(protocol.subprocess, 'run', lambda argv, **kw: seen.update(kw) or Done())
    protocol.verify(b'raw', b'sig', tmp_path / 'allowed')
    env = seen['env']
    assert not any(key.upper().endswith('_POSIX_FD_STATE') for key in env)
    assert env['KEEP_ME'] == 'yes'


def test_verify_env_filter_ignores_case():
    env = protocol.child_env({'abc_posix_fd_state': 'x', 'PATH': 'p'})
    assert env == {'PATH': 'p'}


def test_verify_timeout_is_a_protocol_error(monkeypatch, tmp_path):
    def hang(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw.get('timeout'))
    monkeypatch.setattr(protocol.subprocess, 'run', hang)
    with pytest.raises(protocol.ProtocolError, match='timed out'):
        protocol.verify(b'raw', b'sig', tmp_path / 'allowed')


def test_unexpected_error_reports_class_name_only(monkeypatch, capsys):
    class Secretive(RuntimeError):
        pass

    def boom(env):
        raise Secretive('C:\\Users\\example\\secret-content')
    monkeypatch.setattr(receiver, 'Config', boom)
    monkeypatch.setattr(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'')))
    assert receiver.main() == 1
    reply = json.loads(capsys.readouterr().out)
    assert reply['error']['message'] == 'receiver could not complete operation (Secretive)'
    assert 'secret' not in json.dumps(reply)
