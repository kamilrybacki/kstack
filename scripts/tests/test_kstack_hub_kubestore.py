"""KubeStore specifics. The store contract itself runs over both backends in test_kstack_hub_store.py."""
from pathlib import Path
import socket
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub import HubError  # noqa: E402
from kstack_hub.kubestore import KubeStore  # noqa: E402
from kstack_hub.store import Conflict  # noqa: E402
from kube_fake import FakeKube  # noqa: E402

TOKEN = 'fake-token-0123456789'
D1 = 'sha256:' + '1' * 64
SHA = 'a' * 40
NOW = '2026-01-01T00:00:00Z'
OBJECT_PATH = '/apis/kstack.homelab/v1alpha1/namespaces/kstack-hub/kstacksubscriptions/main-host'


@pytest.fixture
def sa(tmp_path):
    directory = tmp_path / 'sa'
    directory.mkdir()
    (directory / 'token').write_text(TOKEN)
    (directory / 'namespace').write_text('kstack-hub\n')
    return directory


@pytest.fixture
def fake():
    with FakeKube(TOKEN) as fake:
        yield fake


@pytest.fixture
def store(fake, sa):
    store = KubeStore(base_url=fake.url, sa_dir=sa, clock=lambda: NOW)
    store.set_subscription('main-host', ['claude'])
    return store


def test_status_goes_through_the_status_subresource(fake, store):
    store.allocate('main-host', D1, SHA, 'apply', NOW)
    writes = [(method, path) for method, path, _ in fake.requests if method != 'GET']
    assert writes == [('POST', OBJECT_PATH.rsplit('/', 1)[0]), ('PUT', OBJECT_PATH + '/status')]
    assert fake.objects[('kstack-hub', 'main-host')]['status']['target']['generation'] == 1


def test_spec_write_keeps_status(store):
    store.allocate('main-host', D1, SHA, 'apply', NOW)
    store.set_subscription('main-host', ['claude', 'pi'])
    state = store.get('main-host')
    assert state['target']['generation'] == 1 and state['subscription']['harnesses'] == ['claude', 'pi']


def test_token_is_read_on_every_request(fake, sa, store):
    fake.token = 'rotated-token'
    (sa / 'token').write_text('rotated-token')
    assert store.get('main-host') is not None
    assert fake.requests[-1][2] == 'Bearer rotated-token'


def test_rejected_token_is_an_error_without_the_token(fake, store):
    fake.token = 'something-else'
    with pytest.raises(HubError) as raised:
        store.get('main-host')
    assert '401' in str(raised.value) and TOKEN not in str(raised.value)


def test_unset_expected_retries_a_concurrent_write(fake, store):
    bumps = []

    def once(fake, namespace, name):
        if not bumps:
            bumps.append(name)
            fake.bump(namespace, name)
    fake.before_write = once
    assert store.allocate('main-host', D1, SHA, 'apply', NOW) == 1
    assert bumps == ['main-host']


def test_expected_version_is_never_retried(fake, store):
    version = store.get('main-host')['resource_version']
    fake.before_write = lambda fake, namespace, name: fake.bump(namespace, name)
    with pytest.raises(Conflict):
        store.allocate('main-host', D1, SHA, 'apply', NOW, expected=version)


def test_persistent_conflict_gives_up(fake, store):
    fake.before_write = lambda fake, namespace, name: fake.bump(namespace, name)
    with pytest.raises(Conflict):
        store.allocate('main-host', D1, SHA, 'apply', NOW)


def test_create_race_is_retried_as_an_update(fake, sa):
    store = KubeStore(base_url=fake.url, sa_dir=sa, clock=lambda: NOW)
    other = KubeStore(base_url=fake.url, sa_dir=sa, clock=lambda: NOW)

    def racer(fake, namespace, name):
        fake.before_write = None
        other.set_subscription('main-host', ['pi'])
    fake.before_write = racer
    store.set_subscription('main-host', ['claude'])
    assert store.get('main-host')['subscription']['harnesses'] == ['claude']


def test_namespace_scopes_objects(fake, sa, store):
    other = KubeStore(base_url=fake.url, sa_dir=sa, namespace='elsewhere')
    assert other.list() == [] and other.get('main-host') is None
    assert store.list() == ['main-host']


def test_in_cluster_config(monkeypatch, sa):
    monkeypatch.setenv('KUBERNETES_SERVICE_HOST', '10.0.0.1')
    monkeypatch.setenv('KUBERNETES_SERVICE_PORT', '6443')
    store = KubeStore(sa_dir=sa)
    assert store.base_url == 'https://10.0.0.1:6443' and store.namespace == 'kstack-hub'
    monkeypatch.setenv('KUBERNETES_SERVICE_HOST', 'fd00::1')
    assert KubeStore(sa_dir=sa, namespace='other').base_url == 'https://[fd00::1]:6443'
    assert KubeStore(sa_dir=sa, namespace='other').namespace == 'other'


def test_in_cluster_config_needs_the_service_host(monkeypatch, sa):
    monkeypatch.delenv('KUBERNETES_SERVICE_HOST', raising=False)
    with pytest.raises(HubError, match='KUBERNETES_SERVICE_HOST'):
        KubeStore(sa_dir=sa)


def test_namespace_must_be_known_and_valid(tmp_path, fake):
    with pytest.raises(HubError, match='namespace'):
        KubeStore(base_url=fake.url, sa_dir=tmp_path / 'missing')
    with pytest.raises(HubError, match='namespace'):
        KubeStore(base_url=fake.url, sa_dir=tmp_path, namespace='Bad_NS')


def test_https_needs_the_service_account_ca(monkeypatch, sa):
    monkeypatch.setenv('KUBERNETES_SERVICE_HOST', '10.0.0.1')
    monkeypatch.setenv('KUBERNETES_SERVICE_PORT', '443')
    with pytest.raises(HubError, match='CA'):
        KubeStore(sa_dir=sa).get('main-host')


def test_base_url_must_be_http(sa):
    with pytest.raises(HubError):
        KubeStore(base_url='ftp://127.0.0.1:1', sa_dir=sa)


def test_unreachable_api_is_an_error(sa):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    with pytest.raises(HubError, match='unreachable'):
        KubeStore(base_url=f'http://127.0.0.1:{port}', sa_dir=sa, timeout=2).get('main-host')


def test_server_errors_are_hub_errors(fake, store):
    fake.handle = lambda method, path, body: (500, {'reason': 'InternalError', 'message': 'boom'})
    with pytest.raises(HubError, match='500'):
        store.get('main-host')


# --- transient 429 / 503 on a read are retried with backoff ---------------------------------------

def flaky(fake, failures):
    """Answer the first `failures` requests with each status in turn, then behave normally."""
    real, pending = fake.handle, list(failures)

    def handle(method, path, body):
        if pending:
            return pending.pop(0), {'reason': 'TooManyRequests'}
        return real(method, path, body)
    fake.handle = handle
    return pending


def sleeping_store(fake, sa, sleeps):
    return KubeStore(base_url=fake.url, sa_dir=sa, clock=lambda: NOW, sleep=sleeps.append)


@pytest.mark.parametrize('status', [429, 503])
def test_list_retries_a_transient_throttle(fake, sa, store, status):
    sleeps = []
    flaky(fake, [status, status])
    assert sleeping_store(fake, sa, sleeps).list() == ['main-host']
    assert len(sleeps) == 2 and all(0 < pause <= 5 for pause in sleeps)


def test_throttle_gives_up_after_three_attempts(fake, sa, store):
    sleeps = []
    pending = flaky(fake, [429, 429, 429, 429])
    with pytest.raises(HubError, match='429'):
        sleeping_store(fake, sa, sleeps).list()
    assert len(sleeps) == 2 and pending == [429]       # three requests made, one left unread


@pytest.mark.parametrize('header, expected', [('2', 2), ('900', 5), ('0', 0), ('soon', None)])
def test_retry_after_is_honored_and_capped(fake, sa, store, header, expected):
    sleeps = []
    fake.reply_headers = {'Retry-After': header}
    flaky(fake, [429])
    sleeping_store(fake, sa, sleeps).list()
    assert len(sleeps) == 1
    assert sleeps[0] == expected if expected is not None else 0 < sleeps[0] <= 5   # junk: default backoff


def test_backoff_grows_without_retry_after(fake, sa, store):
    sleeps = []
    flaky(fake, [503, 503])
    sleeping_store(fake, sa, sleeps).list()
    assert 0 < sleeps[0] < sleeps[1] <= 5


@pytest.mark.parametrize('status', [401, 403, 500, 502])
def test_other_statuses_are_not_retried(fake, sa, store, status):
    sleeps = []
    pending = flaky(fake, [status, status])
    with pytest.raises(HubError, match=str(status)):
        sleeping_store(fake, sa, sleeps).list()
    assert sleeps == [] and pending == [status]
