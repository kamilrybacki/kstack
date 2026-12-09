"""kstack-hub CLI: argument handling and errors, run in process."""
from pathlib import Path
import sys

import pytest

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
