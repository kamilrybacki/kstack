"""No-follow filesystem access shared by every read and write the receiver does.

On POSIX each path is reached through directory descriptors opened one component at a time from "/"
with O_DIRECTORY|O_NOFOLLOW, and every leaf is opened with O_NOFOLLOW and checked with fstat. A
directory that is swapped for a symlink after validation then fails closed (ProtocolError) instead of
redirecting a read or write outside the validated tree. Without dir_fd support (Windows) the helpers
fall back to ordinary path operations.
"""
from __future__ import annotations

import contextlib
import errno
import os
from pathlib import Path
import stat
from typing import NamedTuple

from .protocol import ProtocolError
from . import fsretry


NOFOLLOW = os.name == 'posix' and hasattr(os, 'O_NOFOLLOW') and os.open in os.supports_dir_fd
_DIRECTORY = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
_LEAF = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
         | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_BINARY', 0))
MAX_DEPTH = 64
# Windows reparse tags with this bit are "name surrogates": the entry stands in for another path
# (symlinks 0xA000000C and junctions 0xA0000003). Placeholder tags such as OneDrive's 0x9000001A
# and app-execution aliases 0x8000001B are not, and stay ordinary files and directories.
NAME_SURROGATE = 0x20000000


def is_link_info(info):
    """Whether an lstat result is a symlink or, on Windows, a junction or other name-surrogate reparse point.

    os.lstat reports a junction as a plain directory, so S_ISLNK alone misses it.
    """
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_reparse_tag', 0) & NAME_SURROGATE)


def is_symlink(path):
    """Drop-in for the pathlib symlink test that also sees junctions. Missing paths and unreadable names are not links."""
    try:
        return is_link_info(os.lstat(path))
    except (OSError, ValueError):
        return False


def ancestor_error(exc):
    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
        return ProtocolError('target ancestor changed')
    return exc


def open_child(fd, part):
    try:
        return os.open(part, _DIRECTORY, dir_fd=fd)
    except OSError as exc:
        raise ancestor_error(exc) from None


@contextlib.contextmanager
def parent_fd(path, *, create=False):
    """Yield (directory fd, leaf name) for path without following any symlinked component.

    A missing ancestor raises FileNotFoundError unless create is set; a symlinked or
    non-directory ancestor raises ProtocolError.
    """
    parts = Path(os.path.abspath(path)).parts
    fd = os.open(parts[0], _DIRECTORY)
    try:
        for part in parts[1:-1]:
            try:
                child = os.open(part, _DIRECTORY, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o777, dir_fd=fd)
                child = open_child(fd, part)
            except OSError as exc:
                raise ancestor_error(exc) from None
            os.close(fd)
            fd = child
        yield fd, parts[-1]
    finally:
        os.close(fd)


def read_leaf(fd, name):
    """Read a regular file by name inside fd without following a symlink leaf."""
    with open_leaf(fd, name) as stream:
        return stream.read(), stat.S_IMODE(os.fstat(stream.fileno()).st_mode)


def open_leaf(fd, name):
    """Open a regular file by name inside fd without following links or blocking on a FIFO."""
    handle = os.open(name, _LEAF, dir_fd=fd)
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError(errno.EINVAL, 'not a regular file', name)
        return os.fdopen(handle, 'rb')
    except BaseException:
        os.close(handle)
        raise


def lstat_leaf(fd, name):
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def lstat(path):
    """lstat of the leaf, or None when it or an ancestor is missing. A swapped ancestor is a ProtocolError."""
    if not NOFOLLOW:
        try:
            return os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return None
    try:
        with parent_fd(path) as (fd, name):
            return lstat_leaf(fd, name)
    except FileNotFoundError:
        return None


def kind(path):
    """'missing', 'link', 'dir', 'file' or 'special' for the leaf, never following it."""
    info = lstat(path)
    if info is None:
        return 'missing'
    if is_link_info(info):
        return 'link'
    if stat.S_ISDIR(info.st_mode):
        return 'dir'
    return 'file' if stat.S_ISREG(info.st_mode) else 'special'


def read_file(path):
    """(bytes, permission bits) of a regular file. FileNotFoundError when missing; a link leaf is an OSError."""
    if not NOFOLLOW:
        with open_regular(path) as stream:
            return stream.read(), stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
    with parent_fd(path) as (fd, name):
        return read_leaf(fd, name)


def read_bytes(path):
    return read_file(path)[0]


def read_text(path):
    return read_bytes(path).decode('utf-8')


def open_regular(path):
    """Open a regular file without following links or blocking on a FIFO; anything else is an OSError."""
    if not NOFOLLOW:
        handle = os.open(path, _LEAF)
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                raise OSError(errno.EINVAL, 'not a regular file', str(path))
            return os.fdopen(handle, 'rb')
        except BaseException:
            os.close(handle)
            raise
    with parent_fd(path) as (fd, name):
        return open_leaf(fd, name)


def readlink(path):
    if not NOFOLLOW:
        return os.readlink(path)
    with parent_fd(path) as (fd, name):
        return os.readlink(name, dir_fd=fd)


@contextlib.contextmanager
def open_dir(path):
    """Yield a no-follow descriptor for a directory (the leaf may not be a link). Without dir_fd support, None."""
    if not NOFOLLOW:
        yield None
        return
    with parent_fd(path) as (fd, name):
        child = open_child(fd, name) if name else os.dup(fd)
    try:
        yield child
    finally:
        os.close(child)


def listdir(path):
    """Sorted names in a directory reached without following any link."""
    with open_dir(path) as fd:
        with os.scandir(path if fd is None else fd) as entries:
            return sorted(entry.name for entry in entries)


class Entry(NamedTuple):
    relative: str
    name: str
    mode: int
    fd: int | None
    path: Path
    reparse_tag: int = 0

    def is_dir(self):
        return stat.S_ISDIR(self.mode) and not self.is_link()

    def is_link(self):
        return stat.S_ISLNK(self.mode) or bool(self.reparse_tag & NAME_SURROGATE)

    def is_file(self):
        return stat.S_ISREG(self.mode)

    def readlink(self):
        return os.readlink(self.name, dir_fd=self.fd) if self.fd is not None else os.readlink(self.path)

    def link_is_dir(self):
        """Whether a link entry points at a directory (metadata only; nothing is read)."""
        try:
            return stat.S_ISDIR((os.stat(self.name, dir_fd=self.fd) if self.fd is not None else os.stat(self.path)).st_mode)
        except OSError:
            return False

    def open(self):
        return open_leaf(self.fd, self.name) if self.fd is not None else open_regular(self.path)


def walk(root):
    """Yield every entry under root, descending into real directories only.

    Directories are entered through no-follow descriptors, so an entry swapped for a link between
    listing and descent raises ProtocolError. Entries stream lazily: a caller that stops early stops the scan.
    """
    root = Path(root)
    with open_dir(root) as fd:
        yield from _walk(fd, root, '', 0)


def _walk(fd, directory, prefix, depth):
    if depth > MAX_DEPTH:
        raise ProtocolError('directory tree too deep')
    with os.scandir(directory if fd is None else fd) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            relative = prefix + entry.name
            path = directory / entry.name
            link = is_link_info(info)
            yield Entry(relative, entry.name, info.st_mode, fd, path, getattr(info, 'st_reparse_tag', 0))
            if stat.S_ISDIR(info.st_mode) and not link:
                if fd is None:
                    yield from _walk(None, path, relative + '/', depth + 1)
                else:
                    child = open_child(fd, entry.name)
                    try:
                        yield from _walk(child, path, relative + '/', depth + 1)
                    finally:
                        os.close(child)


# --- descriptor-relative maintenance: enumerate, delete, replace, sync ---------------------------------------

def fsync_dir(path):
    """Flush a directory's entries to disk through a no-follow descriptor. A no-op without dir_fd support."""
    if not NOFOLLOW:
        return
    with open_dir(path) as fd:
        os.fsync(fd)


def _remove_children(fd, depth):
    if depth > MAX_DEPTH:
        raise ProtocolError('directory tree too deep')
    with os.scandir(fd) as entries:
        listing = [(entry.name, entry.stat(follow_symlinks=False).st_mode) for entry in entries]
    for name, mode in listing:
        if stat.S_ISDIR(mode):
            child = open_child(fd, name)
            try:
                _remove_children(child, depth + 1)
            finally:
                os.close(child)
            fsretry.rmdir(name, dir_fd=fd)
        else:
            fsretry.unlink(name, dir_fd=fd)


def remove_at(fd, name):
    """Delete name inside fd: a directory recursively, anything else (links included) as a leaf. Never follows a link."""
    info = lstat_leaf(fd, name)
    if info is None:
        return
    if not stat.S_ISDIR(info.st_mode):
        fsretry.unlink(name, dir_fd=fd)
        return
    child = open_child(fd, name)
    try:
        _remove_children(child, 0)
    finally:
        os.close(child)
    fsretry.rmdir(name, dir_fd=fd)


def unlink_leaf(path):
    """Unlink one non-directory leaf through its parent descriptor, never recursing.

    Returns True when the leaf is gone (or was already missing) and False when it is a directory,
    which is left untouched for the caller to report.
    """
    if not NOFOLLOW:
        target = Path(path)
        if target.is_dir() and not is_symlink(target):
            return False
        fsretry.unlink(target, missing_ok=True)
        return True
    try:
        with parent_fd(path) as (fd, name):
            info = lstat_leaf(fd, name)
            if info is None:
                return True
            if stat.S_ISDIR(info.st_mode):
                return False
            try:
                fsretry.unlink(name, dir_fd=fd)
            except (IsADirectoryError, PermissionError):
                if stat.S_ISDIR(lstat_leaf(fd, name).st_mode):
                    return False
                raise
    except FileNotFoundError:
        pass
    return True


def remove_tree(path):
    """Delete a leaf (recursively for a directory) reached without following links. A missing leaf is fine."""
    if not NOFOLLOW:
        target = Path(path)
        if is_symlink(target) or not target.is_dir():
            fsretry.unlink(target, missing_ok=True)
        else:
            import shutil
            fsretry.rmtree(target)
        return
    try:
        with parent_fd(path) as (fd, name):
            remove_at(fd, name)
    except FileNotFoundError:
        pass


def rename_at(source, target):
    """Atomically rename source over target; both must live in the same directory (renameat on one descriptor)."""
    if not NOFOLLOW:
        fsretry.replace(source, target)
        return
    with parent_fd(source) as (fd, name):
        with parent_fd(target) as (other, leaf):
            if os.fstat(fd).st_ino != os.fstat(other).st_ino or os.fstat(fd).st_dev != os.fstat(other).st_dev:
                raise ProtocolError('rename across directories')
        fsretry.replace(name, leaf, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)


def read_prefix(path, limit):
    """At most `limit` bytes from the start of a regular file; the size check uses the open handle."""
    with open_regular(path) as stream:
        return stream.read(limit)


def survey(path, size_limit, prefix_limit):
    """List a directory through one pinned descriptor.

    Yields (name, kind, detail) per entry. A link carries (target, dangling); a regular file no larger than
    size_limit carries its first prefix_limit bytes, sized on the open handle. A missing directory yields nothing.
    """
    if kind(path) != 'dir':
        return []
    found = []
    with open_dir(path) as fd:
        if fd is None:
            for name in sorted(os.listdir(path)):
                found.append(_survey_path(Path(path) / name, name, size_limit, prefix_limit))
            return [item for item in found if item]
        with os.scandir(fd) as entries:
            names = sorted(entry.name for entry in entries)
        for name in names:
            info = lstat_leaf(fd, name)
            if info is None:
                continue
            if is_link_info(info):
                target = os.readlink(name, dir_fd=fd)
                dangling = lstat_leaf_follow(fd, name) is None
                found.append((name, 'link', (target, dangling)))
            elif stat.S_ISREG(info.st_mode):
                try:
                    with open_leaf(fd, name) as stream:
                        if os.fstat(stream.fileno()).st_size > size_limit:
                            continue
                        found.append((name, 'file', stream.read(prefix_limit)))
                except OSError:
                    continue
    return found


def lstat_leaf_follow(fd, name):
    try:
        return os.stat(name, dir_fd=fd)
    except OSError:
        return None


def _survey_path(path, name, size_limit, prefix_limit):
    if is_symlink(path):
        return (name, 'link', (os.readlink(path), not path.exists()))
    if path.is_file() and path.stat().st_size <= size_limit:
        with path.open('rb') as stream:
            return (name, 'file', stream.read(prefix_limit))
    return None
