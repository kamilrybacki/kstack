"""Static checks on install-kstack-receiver.ps1; a -WhatIf run happens when pwsh is available."""
from pathlib import Path
import re
import os
import shutil
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'install-kstack-receiver.ps1'
WORKFLOW = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'kstack-hub.yml'
PUSH_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExamplePushExamplePushExamplePushExamplePu'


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


def test_push_key_is_a_mandatory_parameter(text):
    assert re.search(r'\[Parameter\(Mandatory[^\]]*\]\s*\[string\]\s*\$PushPublicKey', text)


def test_push_key_is_validated_like_hub_key(text):
    # The same OpenSSH public-key regex must guard both keys.
    assert len(re.findall(r"-notmatch '\^\(ssh-ed25519", text)) == 2


def test_hub_key_to_allowed_signers_and_push_key_to_authorized_keys(text):
    # allowed_signers keeps the hub signing key ...
    assert "namespaces=\"kstack-bundle\" ' + $keyOnly" in text
    # ... while the printed authorized_keys line uses the push key and its comment.
    assert "' + $pushOnly + ' kstack-hub-push'" in text


def test_authorized_keys_command_escapes_double_quotes(text):
    assert '.Replace(\'"\', \'\\"\')' in text


def test_authorized_keys_command_quotes_launcher_path(text):
    # command="\"C:\...\kstack-apply.cmd\"" so a path with spaces stays one argv[0].
    assert "'command=\"\\\"' + $launcherEscaped + '\\\"\",restrict '" in text


def test_launcher_does_not_pass_extra_arguments(text):
    assert '%*' not in text


def test_assert_plain_path_rejects_cmd_metacharacters(text):
    body = re.search(r'function Assert-PlainPath[^{]*\{(.*?)\n\}', text, re.S).group(1)
    for ch in '%"^&|<>!();,=`':
        assert ch in body, ch
    assert r'\r\n' in body


def test_find_python_uses_application_commandtype(text):
    assert text.count('-CommandType Application') >= 2


def test_windowsapps_stub_rejected_case_insensitively(text):
    m = re.search(r"\$c -match '([^']*WindowsApps[^']*)'", text)
    assert m, 'WindowsApps match not found'
    pattern = re.compile(m.group(1))  # .NET and Python agree on this subset
    assert pattern.search('C:\\Users\\example\\AppData\\Local\\Microsoft\\windowsapps\\python.exe')
    assert not pattern.search('C:\\Python312\\python.exe')
    assert not pattern.search('C:\\Tools\\MyWindowsAppsKit\\python.exe')


def test_inline_python_has_no_double_quotes(text):
    # Windows PowerShell 5.1 drops embedded " when it starts a native program,
    # so a python -c snippet containing " arrives broken and Python rejects it.
    snippets = re.findall(r"-c '([^']*)'", text)
    assert snippets
    for snippet in snippets:
        assert '"' not in snippet, snippet


def test_python_probe_tolerates_a_failing_candidate(text):
    # With $ErrorActionPreference = 'Stop', stderr from a native call can throw
    # in PS 5.1; a broken candidate must be skipped, not end the install.
    body = text.split('function Find-Python', 1)[1].split('\n}\n', 1)[0]
    assert body.count('try {') >= 2
    assert 'catch' in body


def test_workflow_installer_steps_pass_push_key_for_both_shells():
    text = WORKFLOW.read_text(encoding='utf-8')
    assert text.count('-PushPublicKey') >= 2
    assert 'shell: pwsh' in text
    assert 'shell: powershell' in text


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
         '-PushPublicKey', PUSH_KEY, '-HostId', 'main-host', '-InstallRoot', str(local / 'kstack'), '-WhatIf'],
        capture_output=True, text=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (local / 'kstack').exists()
    assert 'restrict' in proc.stdout


def test_launcher_takes_install_paths_from_its_own_location(text):
    # Unicode or spaces in %LOCALAPPDATA% must not be encoded into the batch file.
    assert 'KSTACK_APPLY_ALLOWED_SIGNERS=%~dp0allowed_signers' in text
    assert '"%~dp0' in text
    assert 'OEMCodePage' in text
