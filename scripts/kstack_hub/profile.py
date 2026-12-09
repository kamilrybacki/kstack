"""Host profile: {"host", "home", "harnesses"}, validated strictly."""
import json
from pathlib import PurePosixPath
import re

from . import HubError

HARNESSES = ('claude', 'codex', 'agy', 'pi', 'opencode')
KEYS = {'host', 'home', 'harnesses'}
HOST = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$')


def validate_profile(profile):
    if not isinstance(profile, dict) or set(profile) != KEYS:
        raise HubError('profile must have exactly the keys host, home, harnesses')
    host, home, harnesses = profile['host'], profile['home'], profile['harnesses']
    if not isinstance(host, str) or not HOST.match(host):
        raise HubError('profile host must be a simple host identifier')
    if (not isinstance(home, str) or not PurePosixPath(home).is_absolute() or '\x00' in home
            or '..' in PurePosixPath(home).parts):
        raise HubError('profile home must be an absolute path')
    if (not isinstance(harnesses, list) or len(set(map(str, harnesses))) != len(harnesses)
            or any(h not in HARNESSES for h in harnesses)):
        raise HubError('profile harnesses must be distinct names from ' + ', '.join(HARNESSES))
    return {'host': host, 'home': home, 'harnesses': list(harnesses)}


def load_profile(path):
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise HubError('cannot read profile') from exc
    return validate_profile(data)
