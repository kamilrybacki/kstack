"""Hub inventory: the allowlist of hosts and the only source of their connection facts.

Shape: {"version": 1, "hosts": {"<host-id>": {"address", "port", "user", "host_key", "home",
"harnesses"[, "kstack_root", "os"]}}}. Unknown keys are rejected. A subscription may narrow the harnesses of a host, never
its address, user, port, host key or home.
"""
import base64
import binascii
import ipaddress
import json
import re
import struct

from . import HubError
from .profile import HARNESSES, check_home, check_host_id, check_os, validate_profile

ENTRY_KEYS = {'address', 'port', 'user', 'host_key', 'home', 'harnesses'}
OPTIONAL_ENTRY_KEYS = {'kstack_root', 'os'}
LABEL = r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
HOSTNAME = re.compile(rf'{LABEL}(?:\.{LABEL})*')
USER = re.compile(r'[A-Za-z0-9_][A-Za-z0-9._-]{0,31}')
KEY_TYPES = ('ssh-ed25519', 'ecdsa-sha2-nistp256', 'ecdsa-sha2-nistp384', 'ecdsa-sha2-nistp521', 'ssh-rsa')
HOST_KEY = re.compile(r'(?P<type>[a-z0-9-]+) (?P<blob>[A-Za-z0-9+/]+={0,2})')


def _address(value):
    if not isinstance(value, str) or not value or len(value) > 253:
        raise HubError('inventory address must be an IP address or hostname')
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        pass
    if not HOSTNAME.fullmatch(value):
        raise HubError('inventory address must be an IP address or hostname')
    return value


def _port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise HubError('inventory port must be an integer from 1 to 65535')
    return value


def _user(value):
    if not isinstance(value, str) or not USER.fullmatch(value):
        raise HubError('inventory user must be a plain login name')
    return value


def _home(value, os_name='posix', name='home'):
    if not check_home(value, os_name):
        raise HubError(f'inventory {name} must be an absolute path')
    return value


def _host_key(value):
    match = HOST_KEY.fullmatch(value) if isinstance(value, str) else None
    if match is None or match['type'] not in KEY_TYPES:
        raise HubError('inventory host_key must be one "<type> <base64>" line')
    try:
        blob = base64.b64decode(match['blob'], validate=True)
        (length,) = struct.unpack('>I', blob[:4])
        declared = blob[4:4 + length].decode('ascii')
    except (binascii.Error, struct.error, UnicodeDecodeError) as exc:
        raise HubError('inventory host_key is not a valid public key') from exc
    if declared != match['type']:
        raise HubError('inventory host_key type does not match its key data')
    return value


def _harnesses(value):
    if (not isinstance(value, list) or not value or len(set(map(str, value))) != len(value)
            or any(h not in HARNESSES for h in value)):
        raise HubError('inventory harnesses must be distinct names from ' + ', '.join(HARNESSES))
    return list(value)


def _entry(host_id, entry):
    check_host_id(host_id, 'inventory host id')
    if not isinstance(entry, dict) or not ENTRY_KEYS <= set(entry) or set(entry) - ENTRY_KEYS - OPTIONAL_ENTRY_KEYS:
        raise HubError(f'inventory host {host_id} must have the keys ' + ', '.join(sorted(ENTRY_KEYS))
                       + ' and optionally ' + ', '.join(sorted(OPTIONAL_ENTRY_KEYS)))
    os_name = check_os(entry.get('os', 'posix'))
    clean = {'address': _address(entry['address']), 'port': _port(entry['port']), 'user': _user(entry['user']),
            'host_key': _host_key(entry['host_key']), 'home': _home(entry['home'], os_name),
            'harnesses': _harnesses(entry['harnesses'])}
    if 'kstack_root' in entry:
        clean['kstack_root'] = _home(entry['kstack_root'], os_name, 'kstack_root')
    return {**clean, 'os': os_name} if os_name != 'posix' else clean


def validate_inventory(data):
    """Return {host_id: entry} for a valid inventory document, or raise HubError."""
    if not isinstance(data, dict) or set(data) != {'version', 'hosts'}:
        raise HubError('inventory must have exactly the keys version, hosts')
    if type(data['version']) is not int or data['version'] != 1:
        raise HubError('inventory version must be 1')
    if not isinstance(data['hosts'], dict):
        raise HubError('inventory hosts must be an object')
    return {host_id: _entry(host_id, entry) for host_id, entry in data['hosts'].items()}


def load_inventory(path):
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise HubError('cannot read inventory') from exc
    return validate_inventory(data)


def profile_for(host_id, entry, harnesses=None):
    """The bundle profile for a host: home from the inventory, harnesses from the subscription.

    `harnesses` is a list that must be a subset of the inventory's list. Anything else, such as a
    subscription object that tries to carry connection facts, is rejected.
    """
    if harnesses is None:
        harnesses = entry['harnesses']
    if not isinstance(harnesses, list) or any(h not in entry['harnesses'] for h in harnesses):
        raise HubError(f'subscription harnesses for {host_id} must be a list within the inventory harnesses')
    profile = {'host': host_id, 'home': entry['home'], 'harnesses': list(harnesses)}
    if 'kstack_root' in entry:
        profile['kstack_root'] = entry['kstack_root']
    if entry.get('os', 'posix') != 'posix':
        profile['os'] = entry['os']
    return validate_profile(profile)


def known_hosts_lines(entry):
    """The one known_hosts line pinning the inventory host key under the name ssh looks up.

    ssh looks up a bare address on port 22 and [address]:port on any other port, so exactly one form
    is written: a key pinned under the other form would also be trusted for that address and port.
    """
    if entry['port'] == 22:
        return [f"{entry['address']} {entry['host_key']}"]
    return [f"[{entry['address']}]:{entry['port']} {entry['host_key']}"]
