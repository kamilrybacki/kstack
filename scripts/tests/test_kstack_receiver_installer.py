"""Static checks on install-kstack-receiver.ps1; a -WhatIf run happens when pwsh is available."""
from pathlib import Path
import re
import os
import shutil
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'install-kstack-receiver.ps1'


@pytest.fixture(scope='module')
def text():
    return SCRIPT.read_text(encoding='utf-8')


def test_script_exists_and_is_ascii_for_powershell_51(text):
    # Windows PowerShell 5.1 reads a BOM-less file as the ANSI code page; ASCII is safe everywhere.
    text.encode('ascii')


def test_supports_whatif_and_strict_mode(text):
    assert re.search(r'\[CmdletBinding\(SupportsShouldProcess\b', text)
    assert 'Set-StrictMode' in text
    assert "$ErrorActionPreference = 'Stop'" in text
    assert '$PSCmdlet.ShouldProcess' in text


@pytest.mark.parametrize('needle', ['LOCALAPPDATA', 'kstack-apply.cmd', 'kstack-hub', 'restrict',
                                    'administrators_authorized_keys', 'authorized_keys', 'allowed_signers',
                                    'WindowsApps', 'py -3', 'HOME', 'KSTACK_APPLY_ALLOWED_SIGNERS',
                                    'KSTACK_HOST_ID'])
def test_mentions_required_elements(text, needle):
    assert needle in text


def test_hub_key_and_host_are_parameters(text):
    assert re.search(r'\[Parameter\(Mandatory[^\]]*\]\s*\[string\]\s*\$HubPublicKey', text)
    assert re.search(r'\$HostId\b', text)


def test_no_powershell_7_only_syntax(text):
    code = re.sub(r'(?m)^\s*#.*$', '', text)
    for banned in ('??', '?.', '&&', '||', 'ForEach-Object -Parallel', '-Parallel', 'Join-String'):
        assert banned not in code, banned
    assert '#requires -version 7' not in text.lower()


def test_never_edits_authorized_keys_or_touches_real_secrets(text):
    code = re.sub(r'(?m)^\s*#.*$', '', text)
    assert not re.search(r'(Set|Add|Out)-Content[^\n]*authorized_keys', code)
    assert 'icacls' not in code


def test_launcher_does_not_rely_on_path_for_python(text):
    # The launcher must call an absolute python.exe baked at install time.
    assert 'sys.executable' in text


@pytest.mark.skipif(shutil.which('pwsh') is None, reason='pwsh not installed')
def test_whatif_run_changes_nothing(tmp_path):
    key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleExampleExampleExampleExampleExample'
    local = tmp_path / 'local'
    local.mkdir()
    # On Windows the installer needs the real PATH and system variables to find py -3 or python.
    env = dict(os.environ, HOME=str(tmp_path)) if os.name == 'nt' else {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path)}
    proc = subprocess.run(
        ['pwsh', '-NoProfile', '-NonInteractive', '-File', str(SCRIPT), '-HubPublicKey', key,
         '-HostId', 'main-host', '-InstallRoot', str(local / 'kstack'), '-WhatIf'],
        capture_output=True, text=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (local / 'kstack').exists()
    assert 'restrict' in proc.stdout


def test_launcher_takes_install_paths_from_its_own_location(text):
    # Unicode or spaces in %LOCALAPPDATA% must not be encoded into the batch file.
    assert 'KSTACK_APPLY_ALLOWED_SIGNERS=%~dp0allowed_signers' in text
    assert '"%~dp0' in text
    assert 'OEMCodePage' in text
