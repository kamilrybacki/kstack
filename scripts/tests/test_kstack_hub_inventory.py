"""Hub inventory: the only source of address, user, host key and home for a host."""
import base64
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub import HubError  # noqa: E402
from kstack_hub.inventory import known_hosts_lines, load_inventory, profile_for, validate_inventory  # noqa: E402

BLOB = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes(range(32))
KEY = 'ssh-ed25519 ' + base64.b64encode(BLOB).decode()


def inventory(**entry):
    base = {'address': '10.0.0.10', 'port': 22, 'user': 'example', 'host_key': KEY,
            'home': '/home/example', 'harnesses': ['claude', 'codex']}
    base.update(entry)
    return {'version': 1, 'hosts': {'main-host': base}}


def test_valid_inventory_loads(tmp_path):
    path = tmp_path / 'inventory.json'
    path.write_text(json.dumps(inventory()))
    hosts = load_inventory(path)
    assert hosts['main-host']['address'] == '10.0.0.10'
    assert validate_inventory(inventory(address='main.example.invalid', port=2222))['main-host']['port'] == 2222


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(version=2),
    lambda d: d.update(version=True),
    lambda d: d.update(extra=1),
    lambda d: d.update(hosts=[]),
    lambda d: d.pop('hosts'),
    lambda d: d['hosts'].update({'-bad': d['hosts']['main-host']}),
    lambda d: d['hosts'].update({'bad host': d['hosts']['main-host']}),
    lambda d: d['hosts']['main-host'].update(extra='x'),
    lambda d: d['hosts']['main-host'].pop('host_key'),
], ids=['version', 'version-bool', 'top-key', 'hosts-list', 'no-hosts', 'host-dash', 'host-space',
        'entry-key', 'missing-key'])
def test_structure_rejected(mutate):
    data = inventory()
    mutate(data)
    with pytest.raises(HubError):
        validate_inventory(data)


@pytest.mark.parametrize('field,value', [
    ('address', 'example@10.0.0.10'),
    ('address', '10.0.0.10:22'),
    ('address', '-oProxyCommand=x'),
    ('address', 'main host'),
    ('address', 'main.example.invalid\n'),
    ('address', ''),
    ('address', 7),
    ('port', 0),
    ('port', 65536),
    ('port', '22'),
    ('port', True),
    ('user', 'ex@ample'),
    ('user', '-oProxyCommand=x'),
    ('user', 'ex ample'),
    ('user', ''),
    ('home', 'home/example'),
    ('home', '/home/../etc'),
    ('home', '/home/exa\nmple'),
    ('host_key', KEY + '\n'),
    ('host_key', KEY + ' comment'),
    ('host_key', 'command="x" ' + KEY),
    ('host_key', 'ssh-ed25519'),
    ('host_key', 'ssh-ed25519 not-base64!'),
    ('host_key', 'ssh-rsa ' + KEY.split()[1]),
    ('harnesses', ['claude', 'claude']),
    ('harnesses', ['vim']),
    ('harnesses', 'claude'),
], ids=lambda v: repr(v)[:24])
def test_entry_field_rejected(field, value):
    with pytest.raises(HubError):
        validate_inventory(inventory(**{field: value}))


def test_profile_for_uses_inventory_home_and_subscription_harnesses():
    hosts = validate_inventory(inventory())
    assert profile_for('main-host', hosts['main-host']) == {
        'host': 'main-host', 'home': '/home/example', 'harnesses': ['claude', 'codex']}
    assert profile_for('main-host', hosts['main-host'], ['codex'])['harnesses'] == ['codex']
    with pytest.raises(HubError):
        profile_for('main-host', hosts['main-host'], ['pi'])


def test_subscription_cannot_change_address():
    """A subscription supplies only harnesses: connection facts never come from it."""
    hosts = validate_inventory(inventory())
    entry = copy.deepcopy(hosts['main-host'])
    with pytest.raises(HubError):
        profile_for('main-host', entry, {'harnesses': ['claude'], 'address': '10.0.0.99'})
    profile = profile_for('main-host', entry, ['claude'])
    assert set(profile) == {'host', 'home', 'harnesses'}
    assert entry == hosts['main-host']


def test_known_hosts_lines():
    hosts = validate_inventory(inventory())
    assert known_hosts_lines(hosts['main-host']) == [f'10.0.0.10 {KEY}']
    hosts = validate_inventory(inventory(port=2222))
    assert known_hosts_lines(hosts['main-host']) == [f'[10.0.0.10]:2222 {KEY}']
    hosts = validate_inventory(inventory(address='main.example.invalid', port=2222))
    assert known_hosts_lines(hosts['main-host']) == [f'[main.example.invalid]:2222 {KEY}']


@pytest.mark.parametrize('host_id', ['Main-host', 'main_host', 'main.host', 'main-', 'a' * 64, ''])
def test_host_id_must_be_dns_label(host_id):
    data = inventory()
    data['hosts'] = {host_id: data['hosts']['main-host']}
    with pytest.raises(HubError, match='DNS-1123'):
        validate_inventory(data)


@pytest.mark.parametrize('host_id', ['main-host', 'h1', 'a' * 63, '0-host'])
def test_host_id_dns_label_accepted(host_id):
    data = inventory()
    data['hosts'] = {host_id: data['hosts']['main-host']}
    assert list(validate_inventory(data)) == [host_id]


def test_kstack_root_is_optional_and_reaches_the_profile():
    hosts = validate_inventory(inventory(kstack_root='/home/example/src/kstack'))
    assert hosts['main-host']['kstack_root'] == '/home/example/src/kstack'
    assert profile_for('main-host', hosts['main-host'])['kstack_root'] == '/home/example/src/kstack'


def test_kstack_root_absent_leaves_profile_without_it():
    hosts = validate_inventory(inventory())
    assert 'kstack_root' not in hosts['main-host']
    assert 'kstack_root' not in profile_for('main-host', hosts['main-host'])


@pytest.mark.parametrize('value', ['src/kstack', '/home/../etc', '/home/exa\nmple', '', 7, None, ['/x']],
                         ids=lambda v: repr(v)[:24])
def test_kstack_root_invalid_rejected(value):
    with pytest.raises(HubError):
        validate_inventory(inventory(kstack_root=value))
