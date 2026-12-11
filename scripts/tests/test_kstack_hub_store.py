"""Hub generation store: FileStore semantics and conformance with the KstackSubscription CRD."""
import json
from pathlib import Path
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub import HubError  # noqa: E402
from kstack_hub.kubestore import KubeStore  # noqa: E402
from kstack_hub.store import Conflict, FileStore  # noqa: E402
from kube_fake import FakeKube  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CRD = ROOT / 'hub/crds/kstacksubscription.yaml'
D1 = 'sha256:' + '1' * 64
D2 = 'sha256:' + '2' * 64
SHA = 'a' * 40
NOW = '2026-01-01T00:00:00Z'


TOKEN = 'fake-token-0123456789'
NAMESPACE = 'kstack-hub'


class FileBackend:
    def __init__(self, tmp_path):
        self.directory = tmp_path / 'store'

    def make(self, clock=lambda: NOW):
        return FileStore(self.directory, clock=clock)

    def raw(self, host):
        return json.loads((self.directory / f'{host}.json').read_text())


class KubeBackend:
    def __init__(self, tmp_path, fake):
        self.fake = fake
        self.sa = tmp_path / 'sa'
        self.sa.mkdir()
        (self.sa / 'token').write_text(TOKEN + '\n')
        (self.sa / 'namespace').write_text(NAMESPACE)

    def make(self, clock=lambda: NOW):
        return KubeStore(base_url=self.fake.url, sa_dir=self.sa, clock=clock)

    def raw(self, host):
        return self.fake.objects[(NAMESPACE, host)]


@pytest.fixture(params=['file', 'kube'])
def backend(request, tmp_path):
    if request.param == 'file':
        yield FileBackend(tmp_path)
        return
    with FakeKube(TOKEN, validate=assert_object_conforms) as fake:
        yield KubeBackend(tmp_path, fake)


@pytest.fixture
def store(backend):
    store = backend.make()
    store.set_subscription('main-host', ['claude', 'codex'])
    return store


def test_get_unknown_host_is_none(backend):
    assert backend.make().get('main-host') is None
    assert backend.make().list() == []


def test_subscription_state_shape(store):
    state = store.get('main-host')
    assert state['subscription'] == {'harnesses': ['claude', 'codex'], 'enabled': True, 'plugins': False,
                                      'override_digest': None}
    assert state['target'] is None and state['applied'] is None and state['last_error'] is None
    version = state['resource_version']
    assert isinstance(version, str) and version
    store.set_override('main-host', D1)
    assert store.get('main-host')['resource_version'] != version
    assert store.list() == ['main-host']


def test_set_subscription_creates_then_updates(store):
    store.set_subscription('main-host', ['pi'], enabled=False)
    store.set_subscription('other-host', ['claude'])
    assert store.get('main-host')['subscription']['harnesses'] == ['pi']
    assert store.list() == ['main-host', 'other-host']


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


def test_target_persisted_before_push_survives_crash(backend, store):
    """allocate() is durable on its own: a crash before the SSH push leaves the target stored."""
    generation = store.allocate('main-host', D1, SHA, 'apply', NOW)
    reopened = backend.make()
    assert reopened.get('main-host')['target']['generation'] == generation
    assert reopened.allocate('main-host', D1, SHA, 'apply', NOW) == generation + 1


def test_files_are_private_and_writes_atomic(tmp_path):
    store = FileStore(tmp_path / 'store', clock=lambda: NOW)
    store.set_subscription('main-host', ['claude'])
    store.allocate('main-host', D1, SHA, 'apply', NOW)
    directory = tmp_path / 'store'
    assert directory.stat().st_mode & 0o777 == 0o700
    assert (directory / 'main-host.json').stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in directory.iterdir() if p.name.startswith('.') and 'tmp' in p.name) == []


def test_corrupt_state_is_an_error(tmp_path):
    store = FileStore(tmp_path / 'store', clock=lambda: NOW)
    store.set_subscription('main-host', ['claude'])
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


def assert_object_conforms(obj):
    """obj matches the CRD. An API server omits status until the first status write."""
    manifest = crd()
    version = manifest['spec']['versions'][0]
    assert obj['apiVersion'] == f"{manifest['spec']['group']}/{version['name']}"
    assert obj['kind'] == manifest['spec']['names']['kind']
    assert isinstance(obj['metadata']['name'], str) and isinstance(obj['metadata']['resourceVersion'], str)
    assert {'apiVersion', 'kind', 'metadata', 'spec'} <= set(obj) <= {'apiVersion', 'kind', 'metadata', 'spec', 'status'}
    schema = version['schema']['openAPIV3Schema']
    check(schema['properties']['spec'], obj['spec'], '$.spec')
    if 'status' in obj:
        check(schema['properties']['status'], obj['status'], '$.status')


def assert_conforms(backend, host):
    obj = backend.raw(host)
    assert obj['metadata']['name'] == host
    assert_object_conforms(obj)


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


def test_every_written_state_matches_crd(backend, store):
    directory = backend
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


def test_record_drift_keeps_paths_only_and_applied_clears_it(store):
    path = '/home/example/.pi/agent/extensions/alpha.ts'
    store.record_drift('main-host', [path])
    drift = store.get('main-host')['drift']
    assert drift['paths'] == [path] and isinstance(drift['at'], str)
    with pytest.raises(HubError):
        store.record_drift('main-host', [])
    generation = store.allocate('main-host', D1, SHA, 'apply', NOW)
    store.record_result('main-host', generation, {'status': 'applied', 'digest': D1})
    assert store.get('main-host')['drift'] is None


# --- contact tracking (offline threshold) ---------------------------------------------------------

def test_new_subscription_has_no_contact(store):
    state = store.get('main-host')
    assert state['last_contact'] is None and state['first_seen'] is None


def test_unreached_host_counts_from_first_attempt(backend):
    times = iter(['2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z', '2026-01-03T00:00:00Z'])
    store = backend.make(clock=lambda: next(times))
    store.set_subscription('main-host', ['claude'])
    first = store.record_contact('main-host', reached=False)
    assert store.record_contact('main-host', reached=False) == first
    state = store.get('main-host')
    assert state['first_seen'] == first and state['last_contact'] is None
    assert_conforms(backend, 'main-host')


def test_reached_host_records_last_contact(backend):
    times = iter(['2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z', '2026-01-03T00:00:00Z',
                  '2026-01-04T00:00:00Z', '2026-01-05T00:00:00Z'])
    store = backend.make(clock=lambda: next(times))
    store.set_subscription('main-host', ['claude'])
    first = store.record_contact('main-host', reached=False)
    reached = store.record_contact('main-host', reached=True)
    assert reached != first
    assert store.record_contact('main-host', reached=False) == reached
    state = store.get('main-host')
    assert state['last_contact'] == reached and state['first_seen'] == first
    assert_conforms(backend, 'main-host')


def test_record_contact_needs_a_subscription(store):
    with pytest.raises(HubError):
        store.record_contact('other-host', reached=True)


def test_plugins_flag_defaults_off_and_round_trips(backend):
    store = backend.make()
    store.set_subscription('main-host', ['claude'])
    assert store.get('main-host')['subscription']['plugins'] is False
    store.set_subscription('main-host', ['claude'], plugins=True)
    assert store.get('main-host')['subscription']['plugins'] is True
    assert backend.raw('main-host')['spec']['plugins'] is True


@pytest.mark.parametrize('value', [1, 'yes', None, []])
def test_plugins_flag_must_be_a_boolean(backend, value):
    store = backend.make()
    with pytest.raises(HubError, match='plugins'):
        store.set_subscription('main-host', ['claude'], plugins=value)
    assert store.get('main-host') is None


def test_crd_declares_the_plugins_flag():
    spec = json.loads(CRD.read_text())['spec']['versions'][0]['schema']['openAPIV3Schema']['properties']['spec']
    assert spec['properties']['plugins'] == {'type': 'boolean'}
    assert 'plugins' not in spec['required']
