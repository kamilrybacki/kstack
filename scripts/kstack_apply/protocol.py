"""Bounded wire decoding and archive validation; no installation side effects."""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import ntpath
import os
import posixpath
import re
import stat
import struct
import subprocess
import tarfile
import tempfile
from pathlib import Path

MAX_HEADER = 1024 * 1024
MAX_SIGNATURE = 64 * 1024
MAX_BUNDLE = 64 * 1024 * 1024
MAX_MEMBERS = 10000


class ProtocolError(Exception):
    code = 'invalid_request'


class UnsafeTar(ProtocolError):
    code = 'unsafe_tar'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def read_exact(stream, count):
    chunks = bytearray()
    while len(chunks) < count:
        part = stream.read(count - len(chunks))
        if not part:
            raise ProtocolError('truncated envelope')
        chunks.extend(part)
    return bytes(chunks)


def read_field(stream, maximum):
    length = struct.unpack('>I', read_exact(stream, 4))[0]
    if length > maximum:
        raise ProtocolError('envelope field too large')
    return read_exact(stream, length)


def decode(stream):
    raw = read_field(stream, MAX_HEADER)
    signature = read_field(stream, MAX_SIGNATURE)
    bundle = stream.read(MAX_BUNDLE + 1)
    if len(bundle) > MAX_BUNDLE:
        raise ProtocolError('bundle too large')
    try:
        header = json.loads(raw)
        if not isinstance(header, dict) or canonical(header) != raw:
            raise ValueError()
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ProtocolError('header must be canonical JSON') from exc
    return header, raw, signature, bundle


def check_header(header, bundle, host):
    if type(header.get('v')) is not int or header['v'] != 1:
        raise ProtocolError('unsupported version')
    if header.get('op') not in ('apply', 'status', 'rollback', 'recover', 'plan', 'converge'):
        raise ProtocolError('unsupported operation')
    if not isinstance(host, str) or not host or header.get('host') != host:
        raise ProtocolError('host mismatch')
    if type(header.get('generation')) is not int or header['generation'] < 0:
        raise ProtocolError('invalid generation')
    digest = header.get('digest')
    if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ProtocolError('invalid digest')
    if digest != 'sha256:' + hashlib.sha256(bundle).hexdigest():
        raise ProtocolError('digest mismatch')
    issued = header.get('issued_at')
    try:
        if not isinstance(issued, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)', issued):
            raise ValueError()
        datetime.datetime.fromisoformat(issued.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ProtocolError('invalid RFC3339 issued_at') from exc
    if not isinstance(header.get('managed'), dict):
        raise ProtocolError('missing managed set')


def _trusted_windows_dir(path):
    """A local drive-letter absolute path with no dot components; never UNC, device or drive-relative."""
    drive, rest = ntpath.splitdrive(path) if isinstance(path, str) else ('', '')
    parts = [part for part in rest.replace('/', '\\').split('\\')[1:] if part != ''] if rest[:1] in ('\\', '/') else []
    if not re.fullmatch(r'[A-Za-z]:', drive) or not parts or any(part in ('.', '..') for part in parts):
        raise ProtocolError('SystemRoot is required to locate ssh-keygen')
    return ntpath.normpath(path)


def _system_directory_from_api():
    """GetSystemDirectoryW: the OS's own answer, which a child-environment variable cannot spoof."""
    if os.name != 'nt':
        return None
    import ctypes
    buffer = ctypes.create_unicode_buffer(260)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else None


def ssh_keygen_path(*, windows=None, environ=None, system_directory=None):
    """Windows never searches PATH: the inbox OpenSSH client under System32 is the only trusted copy.

    The directory comes from GetSystemDirectoryW when running against the real environment; an
    injected or environment-derived SystemRoot must pass the same local-absolute-path check.
    """
    if windows is None:
        windows = os.name == 'nt'
    if not windows:
        return 'ssh-keygen'
    if system_directory is None and environ is None:
        system_directory = _system_directory_from_api
    directory = system_directory() if system_directory is not None else None
    if directory is None:
        environ = os.environ if environ is None else environ
        root = environ.get('SystemRoot') or environ.get('windir') or ''
        directory = ntpath.join(_trusted_windows_dir(root), 'System32')
    return ntpath.join(_trusted_windows_dir(directory), 'OpenSSH', 'ssh-keygen.exe')


def child_env(environ=None):
    """Environment for ssh-keygen without Win32-OpenSSH's inherited fd map.

    sshd hands its children a `<guid>_POSIX_FD_STATE` variable describing its own handles; a
    grandchild that inherits it reads the wrong stdin handle and blocks forever.
    """
    environ = os.environ if environ is None else environ
    return {key: value for key, value in environ.items() if not key.upper().endswith('_POSIX_FD_STATE')}


def verify(raw, signature, allowed):
    if not allowed or not signature:
        raise ProtocolError('missing signature or allowed signers')
    try:
        with tempfile.TemporaryDirectory(prefix='kstack-verify-') as tmp:
            sig = Path(tmp) / 'signature'
            sig.write_bytes(signature)
            try:
                process = subprocess.run(
                    [ssh_keygen_path(), '-Y', 'verify', '-f', str(allowed), '-I', 'kstack-hub',
                     '-n', 'kstack-bundle', '-s', str(sig)], input=raw,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, env=child_env())
            except subprocess.TimeoutExpired as exc:
                raise ProtocolError('ssh-keygen timed out') from exc
            except OSError as exc:
                raise ProtocolError('ssh-keygen is unavailable') from exc
    except OSError as exc:
        raise ProtocolError('signature scratch directory is unavailable') from exc
    if process.returncode:
        raise ProtocolError('signature verification failed')


_RESERVED = re.compile(r'(?i)(?:con|prn|aux|nul|conin\$|conout\$|com[1-9\u00b9\u00b2\u00b3]|lpt[1-9\u00b9\u00b2\u00b3])')
_WIN_ILLEGAL = re.compile(r'[<>"|?*\x01-\x1f]')


def safe_name(name, *, windows=None):
    """Reject names that escape or alias on POSIX; with windows also drive, stream, device and dot/space names."""
    if windows is None:
        windows = os.name == 'nt'
    if (not isinstance(name, str) or not name or '\\' in name or '\x00' in name
            or ':' in name or name.startswith('/') or ntpath.splitdrive(name)[0] or '..' in name.split('/')):
        raise UnsafeTar('unsafe member path')
    if windows:
        for part in name.split('/'):
            if part in ('', '.'):
                continue
            if _WIN_ILLEGAL.search(part) or part[-1] in '. ' or _RESERVED.fullmatch(part.split('.', 1)[0].rstrip(' ')):
                raise UnsafeTar('unsafe member path')
    return posixpath.normpath(name)


class ArchiveMembers(dict):
    def __init__(self):
        super().__init__()
        self.targets = {}


def validate_tar(data, *, max_members=MAX_MEMBERS, max_size=MAX_BUNDLE, windows=None):
    """Return validated members. Ancestors must be directories, never links."""
    if windows is None:
        windows = os.name == 'nt'
    if len(data) > max_size:
        raise UnsafeTar('archive limits exceeded')
    try:
        members = ArchiveMembers()
        folded = set()
        size = 0
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
            for member in archive:
                name = safe_name(member.name, windows=windows)
                if name in members:
                    raise UnsafeTar('duplicate member path')
                if windows:
                    # NTFS is case-insensitive: Foo and foo name the same file.
                    key = name.casefold()
                    if key in folded:
                        raise UnsafeTar('duplicate member path')
                    folded.add(key)
                if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                    raise UnsafeTar('special member')
                if windows and (member.issym() or member.islnk()):
                    raise UnsafeTar('links are not supported on windows')
                if name == '.' and not member.isdir():
                    raise UnsafeTar('invalid archive root')
                size += member.size
                if len(members) >= max_members or size > max_size or member.size < 0:
                    raise UnsafeTar('archive limits exceeded')
                members[name] = member
        folded_members = {name.casefold(): member for name, member in members.items()} if windows else None
        for name in members:
            parent = posixpath.dirname(name)
            while parent:
                ancestor = folded_members.get(parent.casefold()) if windows else members.get(parent)
                if ancestor is not None and not ancestor.isdir():
                    raise UnsafeTar('non-directory member ancestor')
                parent = posixpath.dirname(parent)

        def resolve(path, visiting=frozenset()):
            parts = path.split('/')
            stack = []
            while parts:
                part = parts.pop(0)
                if part in ('', '.'):
                    continue
                if part == '..':
                    if not stack:
                        raise UnsafeTar('unsafe link')
                    stack.pop()
                    continue
                stack.append(part)
                current = '/'.join(stack)
                member = members.get(current)
                if member and (member.issym() or member.islnk()):
                    if current in visiting or len(visiting) > 40:
                        raise UnsafeTar('cyclic archive link')
                    link = member.linkname
                    if not link or ':' in link or link.startswith('/') or ntpath.splitdrive(link)[0] or '\\' in link or '\x00' in link:
                        raise UnsafeTar('unsafe link')
                    base = posixpath.dirname(current) if member.issym() else ''
                    target = resolve(base + '/' + link if base else link, visiting | {current})
                    stack = [] if target == '.' else target.split('/')
            return '/'.join(stack) or '.'

        for name, member in members.items():
            if member.issym() or member.islnk():
                resolved = resolve(name)
                if member.islnk() and (resolved not in members or not members[resolved].isfile()):
                    raise UnsafeTar('hardlink does not resolve to a file')
                # Store canonical destinations for hardlink extraction, independent of order.
                members.targets[name] = resolved
        return members
    except (tarfile.TarError, OSError, RecursionError) as exc:
        raise UnsafeTar('invalid tar') from exc


def extract_tar(data, destination, members, *, windows=None):
    """Only called after validation, into a newly created private directory."""
    import os
    if windows is None:
        windows = os.name == 'nt'
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
        for name, member in members.items():
            target = destination / name
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open('xb') as output:
                    import shutil
                    shutil.copyfileobj(source, output)
                mode = member.mode & 0o777
                if windows:
                    # chmod only toggles FILE_ATTRIBUTE_READONLY on Windows; never leave a
                    # staged release entry read-only (it must be replaceable/deletable).
                    mode |= stat.S_IWRITE
                target.chmod(mode)
        for name, member in members.items():
            if member.islnk() or member.issym():
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if member.islnk():
                    os.link(destination / members.targets[name], target)
                else:
                    os.symlink(member.linkname, target)
