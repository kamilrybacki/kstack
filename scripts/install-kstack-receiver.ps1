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

.PARAMETER SkipAclCheck
By default the install refuses to continue when InstallRoot is writable by a
principal other than SYSTEM, Administrators or the installing user (anyone who can
write there can replace the code the hub's forced command runs). The check only
reads the ACL; this script never changes one. Pass this switch only for a
throwaway test install.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)]
    [string]$HubPublicKey,
    [Parameter(Mandatory = $true)]
    [string]$PushPublicKey,
    [string]$HostId = 'main-host',
    [string]$InstallRoot = '',
    [string]$SourceRoot = '',
    [switch]$SkipAclCheck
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

# Win32 helpers: MoveFileEx for an atomic replace, GetOEMCP for the console code page cmd.exe reads.
# Only on Windows: the DllImports do not resolve elsewhere (the installer is still
# dry-run-able with pwsh on Linux, which the test-suite does).
$IsWin32 = ([System.Environment]::OSVersion.Platform -eq 'Win32NT')
if ($IsWin32 -and -not ('Kstack.Native' -as [type])) {
    Add-Type -Namespace Kstack -Name Native -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern bool MoveFileEx(string existing, string replacement, uint flags);
[DllImport("kernel32.dll")]
public static extern uint GetOEMCP();
'@
}

# Writes Bytes to Path by way of a unique temp file and MoveFileEx
# (MOVEFILE_REPLACE_EXISTING 1 + MOVEFILE_WRITE_THROUGH 8), so a reader never sees a
# half-written file. Returns $false and touches nothing when Path already holds the bytes.
function Write-AtomicFile([string]$Path, [byte[]]$Bytes) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        $current = [System.IO.File]::ReadAllBytes($Path)
        if ([Convert]::ToBase64String($current) -ceq [Convert]::ToBase64String($Bytes)) { return $false }
    }
    $tmp = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [System.IO.File]::WriteAllBytes($tmp, $Bytes)
        if ($IsWin32) {
            if (-not [Kstack.Native]::MoveFileEx($tmp, $Path, 9)) {
                $code = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
                throw (New-Object System.ComponentModel.Win32Exception($code))
            }
        } else {
            Move-Item -LiteralPath $tmp -Destination $Path -Force
        }
    }
    finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
    }
    return $true
}

# Refuses an InstallRoot that a non-admin, non-installing principal can write to. Reads the
# ACL only; it never changes one.
function Assert-InstallRootAcl([string]$Path) {
    # SYSTEM, Administrators, TrustedInstaller, CREATOR OWNER
    $trusted = @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464', 'S-1-3-0')
    $sidType = [System.Security.Principal.SecurityIdentifier]
    $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $allowed = $trusted + @($me)
    $acl = Get-Acl -LiteralPath $Path
    $owner = $acl.GetOwner($sidType).Value
    if ($allowed -notcontains $owner) { throw "InstallRoot $Path is owned by $owner, not SYSTEM, Administrators or the installing user. Fix the folder permissions or choose another -InstallRoot." }
    $write = [System.Security.AccessControl.FileSystemRights]'WriteData, AppendData, WriteExtendedAttributes, WriteAttributes, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    foreach ($rule in $acl.Access) {
        if ($rule.AccessControlType -ne 'Allow') { continue }
        if (([int]$rule.FileSystemRights -band [int]$write) -eq 0) { continue }
        $sid = $rule.IdentityReference.Translate($sidType).Value
        if ($allowed -contains $sid) { continue }
        throw "InstallRoot $Path is writable by $($rule.IdentityReference) ($sid). Anyone who can write there can replace the code the hub runs. Fix the folder permissions or choose another -InstallRoot."
    }
}

function Test-PublicKey([string]$Value, [string]$What) {
    # A line break is a smuggled second line, not whitespace to flatten.
    if ($Value -match '[\r\n]') { throw "$What must be a single line (found a line break)." }
    $t = $Value.Trim()
    # -cnotmatch: ssh-keygen knows only the lowercase key type names.
    if ($t -cnotmatch '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com) [A-Za-z0-9+/]+={0,2}( [^\r\n]*)?$') {
        throw "$What is not a single OpenSSH public key line."
    }
    $parts = $t.Split(' ')
    return ($parts[0] + ' ' + $parts[1])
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
$keyOnly = Test-PublicKey $HubPublicKey 'HubPublicKey'
$pushOnly = Test-PublicKey $PushPublicKey 'PushPublicKey'
# Same label rule as kstack_hub.profile.HOST_ID and scripts/install-kstack-receiver.
if ($HostId -cnotmatch '^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?\z') { throw "Invalid HostId: $HostId" }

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

# --- install root (created, then checked: nobody else may write there) ------
if ($PSCmdlet.ShouldProcess($InstallRoot, 'prepare install root')) {
    New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
    if (-not $SkipAclCheck) { Assert-InstallRootAcl $InstallRoot }
}

# --- install the release (copy to temp name, then rename) --------------------
if (Test-Path -LiteralPath $releaseDir) {
    Write-Host "release $version already installed"
}
elseif ($PSCmdlet.ShouldProcess($releaseDir, 'install receiver release')) {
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
    $signersBytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($signersLine + "`n")
    if (Write-AtomicFile $signers $signersBytes) { Write-Host 'wrote allowed_signers' } else { Write-Host 'allowed_signers unchanged' }
}

# --- stable launcher (never a symlink; atomically replaced, untouched when identical) ---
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
if ($IsWin32) {
    $oem = [System.Text.Encoding]::GetEncoding([int][Kstack.Native]::GetOEMCP())
} else {
    $oem = New-Object System.Text.UTF8Encoding($false)
}
$cmdText = ($cmdLines -join "`r`n") + "`r`n"
if ($oem.GetString($oem.GetBytes($cmdText)) -ne $cmdText) {
    throw "python path cannot be written in the OEM code page $($oem.CodePage): $python. Install Python under a path with plain letters."
}
if ($PSCmdlet.ShouldProcess($launcher, 'write launcher')) {
    if (Write-AtomicFile $launcher ($oem.GetBytes($cmdText))) { Write-Host 'wrote launcher' } else { Write-Host 'launcher unchanged' }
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
