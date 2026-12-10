<#
.SYNOPSIS
Installs the kstack-apply receiver on a Windows host (PowerShell 5.1 compatible).

.DESCRIPTION
Copies the receiver to <InstallRoot>\<version>, writes a stable launcher
(kstack-apply.cmd) that calls an absolute python.exe, writes the allowed_signers
file for the hub key (principal kstack-hub) and prints the authorized_keys line.
It never edits any authorized_keys file and never changes ACLs. Re-running with
the same sources is a no-op. Use -WhatIf to preview.

.PARAMETER HubPublicKey
Hub signing public key, "ssh-ed25519 AAAA..." (optional trailing comment). Goes only to allowed_signers.

.PARAMETER PushPublicKey
Hub push public key, "ssh-ed25519 AAAA..." (optional trailing comment). Used for the authorized_keys line.

.PARAMETER HostId
Host ID the receiver enforces. Must equal the hub inventory entry.

.PARAMETER InstallRoot
Defaults to %LOCALAPPDATA%\kstack\receiver.

.PARAMETER SourceRoot
Directory holding kstack_apply\ and lib\kstack_env.py. Defaults to this script's
directory (the repo scripts\ folder).
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)]
    [string]$HubPublicKey,
    [Parameter(Mandatory = $true)]
    [string]$PushPublicKey,
    [string]$HostId = 'main-host',
    [string]$InstallRoot = '',
    [string]$SourceRoot = ''
)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

if (-not $SourceRoot) { $SourceRoot = $PSScriptRoot }
if (-not $InstallRoot) {
    if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA is not set; pass -InstallRoot.' }
    $InstallRoot = Join-Path $env:LOCALAPPDATA 'kstack\receiver'
}

function Assert-PlainPath([string]$Path, [string]$What) {
    if ($Path -match '[%"^&|<>!();,=`\r\n]') { throw "$What contains a character unsafe for cmd.exe: $Path" }
}

function Find-Python {
    $candidates = @()
    $py = Get-Command py -CommandType Application -ErrorAction SilentlyContinue
    if ($py) {
        # py -3 : the launcher picks a real interpreter and reports its path.
        try {
            $out = & $py.Source -3 -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) { $candidates += [string]$out }
        } catch { }
    }
    $pyCmd = Get-Command python -CommandType Application -ErrorAction SilentlyContinue
    if ($pyCmd) { $candidates += $pyCmd.Source }
    foreach ($c in $candidates) {
        $c = $c.Trim()
        # The Store stub under WindowsApps only opens the Store; never use it.
        if ($c -match '(?i)\\WindowsApps\\') { continue }
        if (-not (Test-Path -LiteralPath $c)) { continue }
        # No double quotes here: Windows PowerShell 5.1 drops them on the way
        # to a native program.
        try {
            $ver = & $c -c 'import sys; print(*sys.version_info[:2], sep=chr(46))' 2>$null
        } catch { continue }
        if ($LASTEXITCODE -ne 0 -or -not $ver) { continue }
        $parts = ([string]$ver).Trim().Split('.')
        if ([int]$parts[0] -gt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10)) { return $c }
    }
    throw 'No real Python 3.10+ found (tried py -3 and python on PATH; the WindowsApps Store stub is rejected).'
}

# --- validate inputs -------------------------------------------------------
$keyText = ($HubPublicKey -replace '[\r\n]+', ' ').Trim()
if ($keyText -notmatch '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com) [A-Za-z0-9+/=]+( [^\r\n]*)?$') {
    throw 'HubPublicKey is not a single OpenSSH public key line.'
}
$keyParts = $keyText.Split(' ')
$keyOnly = $keyParts[0] + ' ' + $keyParts[1]

$pushText = ($PushPublicKey -replace '[\r\n]+', ' ').Trim()
if ($pushText -notmatch '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com) [A-Za-z0-9+/=]+( [^\r\n]*)?$') {
    throw 'PushPublicKey is not a single OpenSSH public key line.'
}
$pushParts = $pushText.Split(' ')
$pushOnly = $pushParts[0] + ' ' + $pushParts[1]
if ($HostId -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') { throw "Invalid HostId: $HostId" }

$srcApply = Join-Path $SourceRoot 'kstack_apply'
$srcEnv = Join-Path $SourceRoot 'lib\kstack_env.py'
if (-not (Test-Path -LiteralPath $srcApply)) { throw "Missing $srcApply" }
if (-not (Test-Path -LiteralPath $srcEnv)) { throw "Missing $srcEnv" }

$InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
Assert-PlainPath $InstallRoot 'InstallRoot'

# --- version = hash of the files that are installed --------------------------
$files = @(Get-ChildItem -LiteralPath $srcApply -Filter '*.py' -File | Sort-Object Name) + @(Get-Item -LiteralPath $srcEnv)
$sha = [System.Security.Cryptography.SHA256]::Create()
$buf = New-Object System.Collections.Generic.List[byte]
foreach ($f in $files) {
    $buf.AddRange([System.Text.Encoding]::UTF8.GetBytes($f.Name + "`n"))
    $buf.AddRange([System.IO.File]::ReadAllBytes($f.FullName))
}
$hash = ([System.BitConverter]::ToString($sha.ComputeHash($buf.ToArray())) -replace '-', '').ToLower()
$version = $hash.Substring(0, 12)

$python = Find-Python
Assert-PlainPath $python 'python path'
$releaseDir = Join-Path $InstallRoot $version
$launcher = Join-Path $InstallRoot 'kstack-apply.cmd'
$signers = Join-Path $InstallRoot 'allowed_signers'
Assert-PlainPath $releaseDir 'release dir'

Write-Host "kstack receiver version $version"
Write-Host "python: $python"

# --- install the release (copy to temp name, then rename) --------------------
if (Test-Path -LiteralPath $releaseDir) {
    Write-Host "release $version already installed"
}
elseif ($PSCmdlet.ShouldProcess($releaseDir, 'install receiver release')) {
    New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
    $tmp = Join-Path $InstallRoot ('.tmp-' + $version + '-' + [guid]::NewGuid().ToString('N'))
    try {
        New-Item -ItemType Directory -Path (Join-Path $tmp 'kstack_apply') | Out-Null
        New-Item -ItemType Directory -Path (Join-Path $tmp 'lib') | Out-Null
        foreach ($f in $files) {
            if ($f.FullName -eq (Get-Item -LiteralPath $srcEnv).FullName) {
                Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $tmp 'lib')
            }
            else {
                Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $tmp 'kstack_apply')
            }
        }
        $entry = @(
            'import os, sys',
            'here = os.path.dirname(os.path.abspath(__file__))',
            'sys.path.insert(0, here)',
            'from kstack_apply.__main__ import main',
            '# sys.executable is the python baked into kstack-apply.cmd at install time.',
            'raise SystemExit(main())'
        ) -join "`n"
        [System.IO.File]::WriteAllText((Join-Path $tmp 'kstack-apply.py'), $entry + "`n", (New-Object System.Text.UTF8Encoding($false)))
        Move-Item -LiteralPath $tmp -Destination $releaseDir
    }
    finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    }
}

# --- allowed_signers ---------------------------------------------------------
$signersLine = 'kstack-hub namespaces="kstack-bundle" ' + $keyOnly
if ($PSCmdlet.ShouldProcess($signers, 'write allowed_signers')) {
    New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
    [System.IO.File]::WriteAllText($signers, $signersLine + "`n", (New-Object System.Text.UTF8Encoding($false)))
}

# --- stable launcher (never a symlink; rewritten in place each run) ----------
# Paths under InstallRoot are taken from %~dp0 at run time, so a user profile with
# spaces or non-ASCII letters never has to be encoded into the batch file. Only the
# python path is baked in; cmd.exe reads batch files in the OEM code page, so the
# file is written in that code page and refused if the path cannot round-trip.
$cmdLines = @(
    '@echo off',
    'setlocal',
    'if not defined HOME set "HOME=%USERPROFILE%"',
    'if not defined KSTACK_APPLY_ALLOWED_SIGNERS set "KSTACK_APPLY_ALLOWED_SIGNERS=%~dp0allowed_signers"',
    ('if not defined KSTACK_HOST_ID set "KSTACK_HOST_ID=' + $HostId + '"'),
    ('"' + $python + '" "%~dp0' + $version + '\kstack-apply.py"'),
    'exit /b %ERRORLEVEL%'
)
$oem = [System.Text.Encoding]::GetEncoding([System.Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
$cmdText = ($cmdLines -join "`r`n") + "`r`n"
if ($oem.GetString($oem.GetBytes($cmdText)) -ne $cmdText) {
    throw "python path cannot be written in the OEM code page $($oem.CodePage): $python. Install Python under a path with plain letters."
}
if ($PSCmdlet.ShouldProcess($launcher, 'write launcher')) {
    $tmpCmd = $launcher + '.new'
    [System.IO.File]::WriteAllBytes($tmpCmd, $oem.GetBytes($cmdText))
    Move-Item -LiteralPath $tmpCmd -Destination $launcher -Force
}

# --- authorized_keys guidance (printed, never applied) -----------------------
$launcherEscaped = $launcher.Replace('"', '\"')
$akLine = 'command="\"' + $launcherEscaped + '\"",restrict ' + $pushOnly + ' kstack-hub-push'
Write-Host ''
Write-Host 'Add this single line to the authorized_keys file for the account the hub logs in as:'
Write-Host ''
Write-Host $akLine
Write-Host ''
Write-Host 'Which file:'
Write-Host '  Administrator account : C:\ProgramData\ssh\administrators_authorized_keys'
Write-Host '    Its ACL must grant only SYSTEM and Administrators (Full). OpenSSH ignores it otherwise.'
Write-Host '    This applies unless "Match Group administrators" was changed in sshd_config.'
Write-Host '  Standard account      : %USERPROFILE%\.ssh\authorized_keys'
Write-Host 'This script does not edit either file and does not change ACLs.'
Write-Host "Host ID is $HostId; it must match the hub inventory entry."
