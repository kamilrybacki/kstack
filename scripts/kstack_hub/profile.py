"""Host profile: {"host", "home", "harnesses"}, validated strictly."""
import json
import ntpath
from pathlib import PurePosixPath, PureWindowsPath
import re

from . import HubError

HARNESSES = ('claude', 'codex', 'agy', 'pi', 'opencode')
KEYS = {'host', 'home', 'harnesses'}
OPTIONAL_KEYS = {'kstack_root', 'os'}
OSES = ('posix', 'windows')
WINDOWS_HOME = re.compile(r'[A-Za-z]:\\[^<>:"|?*\x00-\x1f\x7f]+')
RESERVED_DEVICE = re.compile(r'(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$')
HOST = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$')
# A hub host id is also a Kubernetes object name, so it must be a DNS-1123 label.
HOST_ID = re.compile(r'^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$')
HOST_ID_RULE = 'must be a DNS-1123 label: lowercase letters, digits and -, alphanumeric at both ends, at most 63 characters'


def check_host_id(host_id, what='host id'):
    """Return host_id if it is a DNS-1123 label, else raise HubError naming the rule."""
    if not isinstance(host_id, str) or not HOST_ID.fullmatch(host_id):
        raise HubError(f'{what} {host_id!r} {HOST_ID_RULE}')
    return host_id


def check_os(value):
    """Return value if it is a supported host OS name, else raise HubError."""
    if not isinstance(value, str) or value not in OSES:
        raise HubError('os must be one of ' + ', '.join(OSES))
    return value


def check_home(home, os_name='posix'):
    """True when home is an absolute, traversal-free path under the semantics of os_name."""
    if not isinstance(home, str) or '\x00' in home or any(ord(c) < 32 or c == '\x7f' for c in home):
        return False
    if os_name == 'windows':
        # Drive-qualified only: no UNC, no \\?\ prefix, no drive-relative C:x, no stream colon.
        # Also a canonical drive path: ntpath.normpath agrees, it has a bounded component count on
        # top of the drive, and no component ends in a dot or space or names a reserved device.
        path = PureWindowsPath(home)
        if not (WINDOWS_HOME.fullmatch(home) and path.is_absolute() and '..' not in path.parts):
            return False
        if '/' in home or ntpath.normpath(home) != home or len(path.parts) < 2:
            return False
        for part in path.parts[1:]:
            if part.endswith('.') or part.endswith(' ') or RESERVED_DEVICE.match(part):
                return False
        return True
    return PurePosixPath(home).is_absolute() and '..' not in PurePosixPath(home).parts


def check_abs_path(value, what, os_name='posix'):
    """Return value if it is an absolute path for os_name without .. or control characters."""
    if not check_home(value, os_name):
        raise HubError(f'{what} must be an absolute path')
    return value


def validate_profile(profile):
    if not isinstance(profile, dict) or not KEYS <= set(profile) or set(profile) - KEYS - OPTIONAL_KEYS:
        raise HubError('profile must have the keys host, home, harnesses and optionally kstack_root, os')
    os_name = check_os(profile.get('os', 'posix'))
    host, home, harnesses = profile['host'], profile['home'], profile['harnesses']
    if not isinstance(host, str) or not HOST.match(host):
        raise HubError('profile host must be a simple host identifier')
    check_abs_path(home, 'profile home', os_name)
    if (not isinstance(harnesses, list) or len(set(map(str, harnesses))) != len(harnesses)
            or any(h not in HARNESSES for h in harnesses)):
        raise HubError('profile harnesses must be distinct names from ' + ', '.join(HARNESSES))
    clean = {'host': host, 'home': home, 'harnesses': list(harnesses)}
    if 'kstack_root' in profile:
        clean['kstack_root'] = check_abs_path(profile['kstack_root'], 'profile kstack_root', os_name)
    # os is carried only when it is not the default, so POSIX profiles keep their exact shape.
    return {**clean, 'os': os_name} if os_name != 'posix' else clean


def load_profile(path):
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise HubError('cannot read profile') from exc
    return validate_profile(data)
