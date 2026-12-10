"""Windows core/protocol/merge semantics, exercised on any OS with injectable windows flags.

No win32 skip: the mode assertions are trivial on Linux, where O_BINARY is 0 and chmod has
no read-only attribute, but the Windows CI job exercises them for real.
"""
import base64
import io
import os
import stat
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import core, merge, protocol  # noqa: E402
from kstack_apply.protocol import ProtocolError, UnsafeTar, safe_name, validate_tar  # noqa: E402


def _tar(members):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as archive:
        for name, payload, mode in members:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = mode
            archive.addfile(info, io.BytesIO(payload))
    return stream.getvalue()


def _config(tmp_path, windows=True):
    home = tmp_path / 'home'
    home.mkdir()
    env = {'HOME': str(home), 'XDG_CONFIG_HOME': str(tmp_path / 'config'),
           'XDG_STATE_HOME': str(tmp_path / 'state')}
    return core.Config(env, windows=windows)


# --- item 1: extraction never leaves a read-only file on Windows -----------------------------------

def test_extract_tar_forces_write_bit_on_windows(tmp_path, monkeypatch):
    data = _tar([('readonly.txt', b'x', 0o444)])
    members = validate_tar(data, windows=True)
    recorded = []
    real = os.chmod

    def spy(path, mode, **kwargs):
        recorded.append(mode)
        real(path, mode, **kwargs)
    monkeypatch.setattr(protocol.os, 'chmod', spy)
    protocol.extract_tar(data, tmp_path, members, windows=True)
    assert recorded and all(mode & stat.S_IWRITE for mode in recorded)


def test_extract_tar_keeps_posix_mode_without_windows(tmp_path, monkeypatch):
    data = _tar([('readonly.txt', b'x', 0o444)])
    members = validate_tar(data, windows=False)
    recorded = []
    real = os.chmod
    monkeypatch.setattr(protocol.os, 'chmod', lambda path, mode, **kw: recorded.append(mode) or real(path, mode, **kw))
    protocol.extract_tar(data, tmp_path, members, windows=False)
    assert recorded == [0o444]


# --- item 2: managed targets use Windows name rules ----------------------------------------------

@pytest.mark.parametrize('raw', ['tools/CON', 'tools/a:b', 'tools/name.'])
def test_target_rejects_windows_hazards(tmp_path, raw):
    cfg = _config(tmp_path, windows=True)
    with pytest.raises(ProtocolError):
        cfg.target(raw)


def test_target_accepts_ordinary_windows_path(tmp_path):
    cfg = _config(tmp_path, windows=True)
    assert cfg.target('tools/notes.txt') == cfg.home / 'tools/notes.txt'


# --- item 3: managed symlinks are refused on Windows ---------------------------------------------

def test_check_managed_rejects_symlinks_on_windows(tmp_path):
    cfg = _config(tmp_path, windows=True)
    members = validate_tar(_tar([('payload', b'x', 0o644)]), windows=True)
    managed = {'files': [{'source': 'payload', 'target': 'tool'}], 'entries': {},
               'symlinks': [{'source': 'payload', 'target': 'link'}]}
    with pytest.raises(ProtocolError):
        core.check_managed(managed, cfg, members)


# --- item 4: illegal characters and case-folded ancestor check -----------------------------------

@pytest.mark.parametrize('name', ['bad|x', 'bad<name', 'bad>name', 'bad"name', 'bad?x', 'bad*x', 'bad\x01x'])
def test_safe_name_rejects_windows_illegal_characters(name):
    with pytest.raises(UnsafeTar):
        safe_name(name, windows=True)


def test_validate_tar_ancestor_check_is_casefolded_on_windows():
    data = _tar([('a', b'', 0o644), ('A/x', b'x', 0o644)])
    with pytest.raises(UnsafeTar):
        validate_tar(data, windows=True)
    assert set(validate_tar(data, windows=False)) == {'a', 'A/x'}


# --- item 5: PowerShell single-quoted literals double every quote character -----------------------

def _powershell_script(command):
    encoded = command.rsplit(' ', 1)[1]
    return base64.b64decode(encoded).decode('utf-16le')


def test_render_command_doubles_all_powershell_quotes():
    argument = "it's \u2018 \u2019 \u201a \u201b end"
    entry = {'program': 'tool', 'args': [argument], 'fail_open': True}
    script = _powershell_script(merge.render_command(entry, windows=True))
    expected = "'it''s \u2018\u2018 \u2019\u2019 \u201a\u201a \u201b\u201b end'"
    assert expected in script


# --- item 6: fail-closed rendering treats an unlaunched program as failure -----------------------

def test_render_command_fail_closed_checks_null_exit_code():
    entry = {'program': 'tool', 'args': [], 'fail_open': False}
    script = _powershell_script(merge.render_command(entry, windows=True))
    assert '$global:LASTEXITCODE = $null' in script
    assert '$null -eq $LASTEXITCODE' in script
    assert 'exit 1' in script
    assert script.index('$global:LASTEXITCODE = $null') < script.index('& ')


def test_render_command_fail_open_ignores_exit_code():
    entry = {'program': 'tool', 'args': [], 'fail_open': True}
    script = _powershell_script(merge.render_command(entry, windows=True))
    assert '$null -eq $LASTEXITCODE' not in script
    assert script.rstrip().endswith('exit 0')


# --- item 7: Windows mode bits are synthetic, so comparison ignores them --------------------------

def test_compare_files_ignores_modes_on_windows(tmp_path):
    one, two = tmp_path / 'one', tmp_path / 'two'
    one.write_bytes(b'same')
    two.write_bytes(b'same')
    one.chmod(0o600)
    two.chmod(0o755)
    assert core.compare_files(one, two, 100, windows=True) == ('same', 4)
    if os.name != 'nt':  # real Windows cannot hold distinct POSIX modes
        assert core.compare_files(one, two, 100, windows=False) == ('different', 0)
