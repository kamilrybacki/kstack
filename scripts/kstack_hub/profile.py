"""Host profile: {"host", "home", "harnesses"}, validated strictly."""
import json
from pathlib import PurePosixPath
import re

from . import HubError

HARNESSES = ('claude', 'codex', 'agy', 'pi', 'opencode')
KEYS = {'host', 'home', 'harnesses'}
OPTIONAL_KEYS = {'kstack_root'}
HOST = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$')
# A hub host id is also a Kubernetes object name, so it must be a DNS-1123 label.
HOST_ID = re.compile(r'^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$')
HOST_ID_RULE = 'must be a DNS-1123 label: lowercase letters, digits and -, alphanumeric at both ends, at most 63 characters'


def check_host_id(host_id, what='host id'):
    """Return host_id if it is a DNS-1123 label, else raise HubError naming the rule."""
    if not isinstance(host_id, str) or not HOST_ID.fullmatch(host_id):
        raise HubError(f'{what} {host_id!r} {HOST_ID_RULE}')
    return host_id


def check_abs_path(value, what):
    """Return value if it is an absolute path without .. or control characters."""
    if (not isinstance(value, str) or not PurePosixPath(value).is_absolute()
            or '..' in PurePosixPath(value).parts or any(ord(c) < 32 or c == '\x7f' for c in value)):
        raise HubError(f'{what} must be an absolute path')
    return value


def validate_profile(profile):
    if not isinstance(profile, dict) or not KEYS <= set(profile) or set(profile) - KEYS - OPTIONAL_KEYS:
        raise HubError('profile must have the keys host, home, harnesses and optionally kstack_root')
    host, home, harnesses = profile['host'], profile['home'], profile['harnesses']
    if not isinstance(host, str) or not HOST.match(host):
        raise HubError('profile host must be a simple host identifier')
    check_abs_path(home, 'profile home')
    if (not isinstance(harnesses, list) or len(set(map(str, harnesses))) != len(harnesses)
            or any(h not in HARNESSES for h in harnesses)):
        raise HubError('profile harnesses must be distinct names from ' + ', '.join(HARNESSES))
    clean = {'host': host, 'home': home, 'harnesses': list(harnesses)}
    if 'kstack_root' in profile:
        clean['kstack_root'] = check_abs_path(profile['kstack_root'], 'profile kstack_root')
    return clean


def load_profile(path):
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise HubError('cannot read profile') from exc
    return validate_profile(data)
