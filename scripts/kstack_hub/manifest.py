"""hub/bundle.json: which repo files land where under the target HOME."""
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path, PurePosixPath

from kstack_apply import safefs

from . import HubError
from .profile import HARNESSES, check_os

TOP = {'version', 'files', 'symlinks'}
TOP_OPTIONAL = {'exclude', 'todo'}
MAPPING = {'root', 'pattern', 'target'}
MAPPING_OPTIONAL = {'recursive', 'harness', 'mode', 'os', 'hidden'}
MODES = ('file', 'exclusive')


@dataclass(frozen=True)
class Mapping:
    source: str
    target: str


def _relative(value, what):
    if not isinstance(value, str) or not value or '\\' in value or '\x00' in value:
        raise HubError(f'manifest {what} must be a relative path')
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts or str(path) != value.rstrip('/') or str(path) == '.':
        raise HubError(f'manifest {what} must be a normalized relative path')
    return str(path)


def _guard_skills(target, mode):
    parts = PurePosixPath(target).parts
    if parts[:2] == ('.claude', 'skills'):
        raise HubError('manifest target is inside .claude/skills, which splicedock owns')
    if mode == 'exclusive' and parts == ('.claude',):
        raise HubError('manifest exclusive target contains .claude/skills, which splicedock owns')


def _mapping(item):
    if not isinstance(item, dict) or not MAPPING <= set(item) or set(item) - MAPPING - MAPPING_OPTIONAL:
        raise HubError('manifest mapping has missing or unknown keys')
    if not isinstance(item['pattern'], str) or not item['pattern'] or '/' in item['pattern']:
        raise HubError('manifest pattern must be a file name glob')
    recursive = item.get('recursive', False)
    if not isinstance(recursive, bool):
        raise HubError('manifest recursive must be a boolean')
    harness = item.get('harness')
    if 'harness' in item and (not isinstance(harness, str) or harness not in HARNESSES):
        raise HubError('manifest harness must be one of ' + ', '.join(HARNESSES))
    os_name = item.get('os')
    if 'os' in item:
        check_os(os_name)
    hidden = item.get('hidden', False)
    if not isinstance(hidden, bool):
        raise HubError('manifest hidden must be a boolean')
    mode = item.get('mode', 'file')
    if mode not in MODES:
        raise HubError('manifest mode must be one of ' + ', '.join(MODES))
    target = _relative(item['target'], 'target')
    _guard_skills(target, mode)
    return {'root': _relative(item['root'], 'root'), 'pattern': item['pattern'],
            'target': target, 'recursive': recursive,
            'harness': harness, 'mode': mode, 'os': os_name, 'hidden': hidden}


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or not TOP <= set(manifest) or set(manifest) - TOP - TOP_OPTIONAL:
        raise HubError('manifest has missing or unknown keys')
    if manifest['version'] != 1:
        raise HubError('unsupported manifest version')
    exclude = manifest.get('exclude', [])
    if not isinstance(exclude, list) or not all(isinstance(p, str) and p for p in exclude):
        raise HubError('manifest exclude must be a list of globs')
    result = {'exclude': list(exclude)}
    for kind in ('files', 'symlinks'):
        if not isinstance(manifest[kind], list):
            raise HubError(f'manifest {kind} must be a list')
        result[kind] = [_mapping(item) for item in manifest[kind]]
    return result


def load_manifest(path):
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise HubError('cannot read manifest') from exc
    return validate_manifest(data)


def _excluded(parts, exclude):
    return any(fnmatch.fnmatchcase(part, pattern) for part in parts for pattern in exclude)


def _walk(repo, mapping, exclude):
    if mapping['hidden']:  # an explicit opt-in lifts only the dotfile excludes, never __pycache__ and the like
        exclude = [pattern for pattern in exclude if not pattern.startswith('.')]
    root = Path(repo) / mapping['root']
    current = Path(repo)
    for part in PurePosixPath(mapping['root']).parts:
        current = current / part
        if safefs.is_symlink(current):
            raise HubError('manifest root passes through a symlink')
    if not root.is_dir():
        raise HubError('manifest root is not a directory: ' + mapping['root'])
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = PurePosixPath(Path(dirpath).relative_to(root).as_posix())
        for name in sorted(dirnames):
            rel = rel_dir / name
            if _excluded(rel.parts, exclude):
                dirnames.remove(name)
            elif safefs.is_symlink(Path(dirpath) / name):
                raise HubError('symlink in source tree: ' + mapping['root'] + '/' + str(rel))
        if not mapping['recursive']:
            dirnames.clear()
        for name in filenames:
            rel = rel_dir / name  # already posix and normalized; os.path.normpath would add backslashes on Windows
            if _excluded(rel.parts, exclude) or not fnmatch.fnmatchcase(name, mapping['pattern']):
                continue
            path = Path(dirpath) / name
            if safefs.is_symlink(path) or not path.is_file():
                raise HubError('non-regular file in source tree: ' + mapping['root'] + '/' + str(rel))
            found.append(Mapping(f"{mapping['root']}/{rel}", f"{mapping['target']}/{rel}"))
    return found


def _active(mapping, harnesses, os_name='posix'):
    """A mapping without a harness is shared. With harnesses=None nothing is filtered.

    A mapping with an os key (for example bash hooks, os "posix") only travels to hosts of that OS.
    """
    if mapping['os'] is not None and mapping['os'] != os_name:
        return False
    return mapping['harness'] is None or harnesses is None or mapping['harness'] in harnesses


def exclusive_dirs(manifest, harnesses=None, os_name='posix'):
    """Target directories the hub fully owns, for the mappings active under these harnesses."""
    return sorted({m['target'] for kind in ('files', 'symlinks') for m in manifest[kind]
                   if m['mode'] == 'exclusive' and _active(m, harnesses, os_name)})


def collect(repo, manifest, harnesses=None, os_name='posix'):
    """Return (files, symlinks) as sorted Mapping lists; targets must be unique."""
    windows = os_name == 'windows'
    result, targets = {}, set()
    for kind in ('files', 'symlinks'):
        items = []
        for mapping in manifest[kind]:
            if not _active(mapping, harnesses, os_name):
                continue
            if windows and kind == 'symlinks':
                raise HubError('symlink mappings are not supported on windows')
            items.extend(_walk(repo, mapping, manifest['exclude']))
        for item in items:
            # NTFS is case-insensitive: Foo and foo name the same file, so one target would win.
            key = item.target.casefold() if windows else item.target
            if key in targets:
                raise HubError('two sources map to one target: ' + item.target)
            targets.add(key)
        result[kind] = sorted(items, key=lambda m: m.target)
    return result['files'], result['symlinks']
