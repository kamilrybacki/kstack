"""Deterministic tar: sorted members, zeroed metadata, regular files and directories only."""
import io
import os
from pathlib import Path, PurePosixPath
import stat
import tarfile

from . import HubError
from kstack_apply.protocol import MAX_BUNDLE, MAX_MEMBERS


def _read(repo, name):
    path = Path(repo) / name
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise HubError('bundle source is not a regular file: ' + name)
    return path.read_bytes(), 0o755 if info.st_mode & stat.S_IXUSR else 0o644


def _info(name, kind, mode, size=0):
    info = tarfile.TarInfo(name)
    info.type, info.mode, info.size = kind, mode, size
    info.mtime = info.uid = info.gid = 0
    info.uname = info.gname = ''
    return info


def build_tar(repo, sources):
    """Archive repo-relative sources; the same inputs always give the same bytes."""
    files = sorted(set(sources))
    dirs = sorted({str(parent) for name in files for parent in PurePosixPath(name).parents if str(parent) != '.'})
    if len(files) + len(dirs) > MAX_MEMBERS:
        raise HubError(f'bundle exceeds {MAX_MEMBERS} members')
    contents, total = {}, 0
    for name in files:
        contents[name] = _read(repo, name)
        total += len(contents[name][0])
        if total > MAX_BUNDLE:
            raise HubError('bundle exceeds the size limit')
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=tarfile.GNU_FORMAT) as archive:
        for name in sorted(files + dirs):
            if name in contents:
                data, mode = contents[name]
                archive.addfile(_info(name, tarfile.REGTYPE, mode, len(data)), io.BytesIO(data))
            else:
                archive.addfile(_info(name, tarfile.DIRTYPE, 0o755))
    data = out.getvalue()
    if len(data) > MAX_BUNDLE:
        raise HubError('bundle exceeds the size limit')
    return data
