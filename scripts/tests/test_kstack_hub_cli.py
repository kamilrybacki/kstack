"""kstack-hub CLI: argument handling and errors, run in process."""
from pathlib import Path
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub.__main__ import main  # noqa: E402
from kstack_hub.store import FileStore  # noqa: E402


@pytest.mark.parametrize('host_id', ['Bad_Host', 'main.host', 'main-'])
def test_subscribe_rejects_non_dns_host_id(tmp_path, capsys, host_id):
    store = tmp_path / 'store'
    code = main(['subscribe', '--store', str(store), '--host', host_id, '--harnesses', 'claude'])
    assert code == 1
    assert 'DNS-1123' in capsys.readouterr().err
    assert FileStore(store).list() == []


def test_subscribe_accepts_dns_host_id(tmp_path):
    store = tmp_path / 'store'
    assert main(['subscribe', '--store', str(store), '--host', 'main-host', '--harnesses', 'claude,codex']) == 0
    assert FileStore(store).get('main-host')['subscription']['harnesses'] == ['claude', 'codex']


TOKEN = 'fake-token-0123456789'


@pytest.fixture
def kube(tmp_path, monkeypatch):
    """Point --store-kind kube at a FakeKube; the CLI builds the store through __main__.KubeStore."""
    from kstack_hub import __main__ as cli
    from kstack_hub.kubestore import KubeStore
    from kube_fake import FakeKube
    sa = tmp_path / 'sa'
    sa.mkdir()
    (sa / 'token').write_text(TOKEN)
    (sa / 'namespace').write_text('kstack-hub\n')
    with FakeKube(TOKEN) as fake:
        monkeypatch.setattr(cli, 'KubeStore',
                            lambda namespace=None: KubeStore(namespace=namespace, base_url=fake.url, sa_dir=sa))
        yield fake


def test_subscribe_and_state_with_kube_store(kube, capsys):
    assert main(['subscribe', '--store-kind', 'kube', '--namespace', 'other-ns', '--host', 'main-host',
                 '--harnesses', 'claude']) == 0
    assert ('other-ns', 'main-host') in kube.objects
    assert main(['state', '--store-kind', 'kube', '--namespace', 'other-ns', '--host', 'main-host']) == 0
    assert '"claude"' in capsys.readouterr().out


def test_kube_store_namespace_defaults_to_service_account(kube):
    assert main(['subscribe', '--store-kind', 'kube', '--host', 'main-host', '--harnesses', 'claude']) == 0
    assert ('kstack-hub', 'main-host') in kube.objects


def test_store_kind_from_environment(kube, monkeypatch):
    monkeypatch.setenv('KSTACK_HUB_STORE_KIND', 'kube')
    monkeypatch.setenv('KSTACK_HUB_NAMESPACE', 'env-ns')
    assert main(['subscribe', '--host', 'main-host', '--harnesses', 'claude']) == 0
    assert ('env-ns', 'main-host') in kube.objects


def test_kube_store_rejects_store_path(tmp_path, capsys):
    code = main(['state', '--store-kind', 'kube', '--store', str(tmp_path / 'store')])
    assert code == 1
    assert '--store' in capsys.readouterr().err


def test_file_store_requires_store_path(capsys):
    assert main(['state', '--store-kind', 'file']) == 1
    assert '--store' in capsys.readouterr().err


def test_namespace_only_with_kube_store(tmp_path, capsys):
    assert main(['state', '--store', str(tmp_path / 'store'), '--namespace', 'other-ns']) == 1
    assert '--namespace' in capsys.readouterr().err


def _serve_ctx(tmp_path, monkeypatch, argv):
    from kstack_hub import __main__ as cli
    seen = {}

    def fake_run(store, load_inventory, make_ctx, interval, **kwargs):
        seen['ctx'] = make_ctx()
        return 0
    monkeypatch.setattr(cli, 'run_serve', fake_run)
    code = main(['serve', '--once', '--inventory', str(tmp_path / 'inventory.json'),
                 '--store', str(tmp_path / 'store'), '--signing-key', 'sign-key-path',
                 '--ssh-key', 'ssh-key-path', *argv])
    return code, seen.get('ctx')


def test_source_sha_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('KSTACK_HUB_SOURCE_SHA', 'a' * 40)
    code, ctx = _serve_ctx(tmp_path, monkeypatch, [])
    assert code == 0 and ctx['source_sha'] == 'a' * 40


def test_source_sha_flag_overrides_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('KSTACK_HUB_SOURCE_SHA', 'a' * 40)
    code, ctx = _serve_ctx(tmp_path, monkeypatch, ['--source-sha', 'b' * 40])
    assert code == 0 and ctx['source_sha'] == 'b' * 40


def test_source_sha_required_without_environment(tmp_path, monkeypatch):
    monkeypatch.delenv('KSTACK_HUB_SOURCE_SHA', raising=False)
    with pytest.raises(SystemExit) as exc:
        _serve_ctx(tmp_path, monkeypatch, [])
    assert exc.value.code == 2
