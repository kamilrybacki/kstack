"""Hub generation store: FileStore semantics and conformance with the KstackSubscription CRD."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub import HubError  # noqa: E402
from kstack_hub.store import Conflict, FileStore  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CRD = ROOT / 'hub/crds/kstacksubscription.yaml'
D1 = 'sha256:' + '1' * 64
D2 = 'sha256:' + '2' * 64
SHA = 'a' * 40
NOW = '2026-01-01T00:00:00Z'


@pytest.fixture
def store(tmp_path):
    store = FileStore(tmp_path / 'store', clock=lambda: NOW)
    store.set_subscription('main-host', ['claude', 'codex'])
    return store


def test_get_unknown_host_is_none(tmp_path):
    assert FileStore(tmp_path / 'store').get('main-host') is None


def test_subscription_state_shape(store):
    state = store.get('main-host')
    assert state['subscription'] == {'harnesses': ['claude', 'codex'], 'enabled': True, 'override_digest': None}
    assert state['target'] is None and state['applied'] is None and state['last_error'] is None
    assert state['resource_version'] == '1'
    assert store.list() == ['main-host']


def test_subscription_validation(store):
    with pytest.raises(HubError):
        store.set_subscription('-bad', ['claude'])
    with pytest.raises(HubError, match='DNS-1123'):
        store.set_subscription('Main_Host', ['claude'])
    with pytest.raises(HubError):
        store.set_subscription('main-host', ['vim'])
    with pytest.raises(HubError):
        store.allocate('other-host', D1, SHA, 'apply', NOW)


def test_allocation_is_monotonic_and_never_reused(store):
    first = store.allocate('main-host', D1, SHA, 'apply', NOW)
    store.record_result('main-host', first, {'status': 'unknown', 'error': {'code': 'unknown', 'message': 'lost'}})
    second = store.allocate('main-host', D1, SHA, 'apply', NOW)
    assert (first, second) == (1, 2)
    store.record_result('main-host', second, {'status': 'applied', 'digest': D1})
    third = store.allocate('main-host', D1, SHA, 'apply', NOW)
    assert third == 3
    assert store.allocate('main-host', D2, SHA, 'apply', NOW, minimum=10) == 11
    state = store.get('main-host')
    assert state['target'] == {'generation': 11, 'digest': D2, 'source_sha': SHA, 'op': 'apply', 'issued_at': NOW}
    assert state['applied'] == {'generation': 2, 'digest': D1, 'at': NOW}


def test_record_result_requires_current_target(store):
    generation = store.allocate('main-host', D1, SHA, 'apply', NOW)
    store.allocate('main-host', D2, SHA, 'apply', NOW)
    with pytest.raises(HubError):
        store.record_result('main-host', generation, {'status': 'applied', 'digest': D1})


def test_failed_result_records_error_and_keeps_applied(store):
    generation = store.allocate('main-host', D1, SHA, 'apply', NOW)
    store.record_result('main-host', generation, {'status': 'applied', 'digest': D1})
    generation = store.allocate('main-host', D2, SHA, 'apply', NOW)
    store.record_result('main-host', generation, {'status': 'rejected',
                                                  'error': {'code': 'invalid_request', 'message': 'no'}})
    state = store.get('main-host')
    assert state['applied']['digest'] == D1
    assert state['last_error'] == {'code': 'invalid_request', 'message': 'no', 'at': NOW}
    store.record_result('main-host', None, {'status': 'error', 'error': {'code': 'home_mismatch', 'message': 'x'}})
    assert store.get('main-host')['last_error']['code'] == 'home_mismatch'


def test_cas_conflict_on_stale_version(store):
    version = store.get('main-host')['resource_version']
    store.allocate('main-host', D1, SHA, 'apply', NOW, expected=version)
    with pytest.raises(Conflict):
        store.allocate('main-host', D1, SHA, 'apply', NOW, expected=version)
    with pytest.raises(Conflict):
        store.set_override('main-host', D1, expected=version)
    store.set_override('main-host', D1, expected=store.get('main-host')['resource_version'])
    assert store.get('main-host')['subscription']['override_digest'] == D1
    store.set_override('main-host', None)
    assert store.get('main-host')['subscription']['override_digest'] is None


def test_target_persisted_before_push_survives_crash(tmp_path, store):
    """allocate() is durable on its own: a crash before the SSH push leaves the target on disk."""
    generation = store.allocate('main-host', D1, SHA, 'apply', NOW)
    reopened = FileStore(tmp_path / 'store')
    assert reopened.get('main-host')['target']['generation'] == generation
    assert reopened.allocate('main-host', D1, SHA, 'apply', NOW) == generation + 1


def test_files_are_private_and_writes_atomic(tmp_path, store):
    store.allocate('main-host', D1, SHA, 'apply', NOW)
    directory = tmp_path / 'store'
    assert directory.stat().st_mode & 0o777 == 0o700
    assert (directory / 'main-host.json').stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in directory.iterdir() if p.name.startswith('.') and 'tmp' in p.name) == []


def test_corrupt_state_is_an_error(tmp_path, store):
    (tmp_path / 'store/main-host.json').write_text('{')
    with pytest.raises(HubError):
        store.get('main-host')


# --- CRD conformance -------------------------------------------------------------------------

def crd():
    # The manifest is written in JSON syntax (valid YAML), so the stdlib can read it.
    return json.loads(CRD.read_text())


def check(schema, value, path='$'):
    """A small structural-schema checker: type, nullable, enum, pattern, minimum, required, properties."""
    import re
    if value is None:
        assert schema.get('nullable') is True, f'{path}: null not allowed'
        return
    kind = schema['type']
    types = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'integer': int}
    assert isinstance(value, types[kind]) and not (kind == 'integer' and isinstance(value, bool)), f'{path}: {kind}'
    if 'enum' in schema:
        assert value in schema['enum'], f'{path}: enum'
    if 'pattern' in schema:
        assert re.search(schema['pattern'], value), f'{path}: pattern'
    if 'minimum' in schema:
        assert value >= schema['minimum'], f'{path}: minimum'
    if kind == 'object':
        properties = schema.get('properties', {})
        assert set(value) <= set(properties), f'{path}: unknown keys {set(value) - set(properties)}'
        for key in schema.get('required', []):
            assert key in value, f'{path}: missing {key}'
        for key, item in value.items():
            check(properties[key], item, f'{path}.{key}')
    if kind == 'array':
        for index, item in enumerate(value):
            check(schema['items'], item, f'{path}[{index}]')


def assert_conforms(directory, host):
    manifest = crd()
    version = manifest['spec']['versions'][0]
    obj = json.loads((directory / f'{host}.json').read_text())
    assert obj['apiVersion'] == f"{manifest['spec']['group']}/{version['name']}"
    assert obj['kind'] == manifest['spec']['names']['kind']
    assert obj['metadata']['name'] == host and isinstance(obj['metadata']['resourceVersion'], str)
    assert set(obj) == {'apiVersion', 'kind', 'metadata', 'spec', 'status'}
    schema = version['schema']['openAPIV3Schema']
    check(schema['properties']['spec'], obj['spec'], '$.spec')
    check(schema['properties']['status'], obj['status'], '$.status')


def test_crd_manifest_shape():
    manifest = crd()
    assert manifest['apiVersion'] == 'apiextensions.k8s.io/v1'
    assert manifest['kind'] == 'CustomResourceDefinition'
    assert manifest['metadata']['name'] == 'kstacksubscriptions.kstack.homelab'
    spec = manifest['spec']
    assert spec['group'] == 'kstack.homelab' and spec['scope'] == 'Namespaced'
    assert spec['names']['kind'] == 'KstackSubscription' and spec['names']['plural'] == 'kstacksubscriptions'
    version, = spec['versions']
    assert version['name'] == 'v1alpha1' and version['served'] and version['storage']
    assert version['subresources'] == {'status': {}}

    def typed(schema):
        assert 'type' in schema
        for child in schema.get('properties', {}).values():
            typed(child)
        if 'items' in schema:
            typed(schema['items'])
    typed(version['schema']['openAPIV3Schema'])


def test_every_written_state_matches_crd(tmp_path, store):
    directory = tmp_path / 'store'
    assert_conforms(directory, 'main-host')
    generation = store.allocate('main-host', D1, SHA, 'apply', NOW)
    assert_conforms(directory, 'main-host')
    store.record_result('main-host', generation, {'status': 'applied', 'digest': D1, 'fingerprint': D2})
    assert_conforms(directory, 'main-host')
    generation = store.allocate('main-host', D2, SHA, 'apply', NOW)
    store.record_result('main-host', generation, {'status': 'unknown', 'error': {'code': 'unknown', 'message': 'm'}})
    assert_conforms(directory, 'main-host')
    store.set_override('main-host', D2)
    store.set_subscription('main-host', ['pi'], enabled=False)
    assert_conforms(directory, 'main-host')
    assert store.get('main-host')['applied']['digest'] == D1


def test_checker_rejects_bad_state():
    status = crd()['spec']['versions'][0]['schema']['openAPIV3Schema']['properties']['status']
    with pytest.raises(AssertionError):
        check(status, {'target': None, 'applied': None, 'last_error': None, 'bogus': 1})
    with pytest.raises(AssertionError):
        check(status, {'target': {'generation': 'one'}, 'applied': None, 'last_error': None})
