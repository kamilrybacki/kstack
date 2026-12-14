"""Hub reconcile gating for managed.mcp (needs the hub server, which uses fcntl: Linux only)."""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub import HubError  # noqa: E402
from kstack_hub import reconcile as hubreconcile  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ISSUED = '2026-01-01T00:00:00Z'
ALL = ['claude', 'codex', 'agy', 'pi', 'opencode']

class FakeStore:
    def __init__(self):
        self.record = {'target': None, 'applied': None, 'subscription': {}}

    def get(self, host_id):
        return self.record

    def allocate(self, *args, **kwargs):
        return 5

    def record_result(self, *args, **kwargs):
        pass

    def record_drift(self, *args, **kwargs):
        pass


class Result:
    def __init__(self, reply):
        self.reply, self.transport = reply, 'ok'


def header_of(envelope):
    size = struct.unpack('>I', envelope[:4])[0]
    return json.loads(envelope[4:4 + size])


def run_reconcile(monkeypatch, features, repo=ROOT, harnesses=('claude', 'codex')):
    pushed = []
    preflight = {'ok': True, 'host': 'main-host', 'generation': 0, 'preflight': {'home': '/home/example'}}
    if features is not None:
        preflight['preflight']['features'] = features

    def fake_preflight(ctx, store, host_id, entry, prof):
        return preflight

    def fake_push(entry, envelope, ssh_key, env=None, timeout=None):
        pushed.append(header_of(envelope))
        return Result({'ok': True, 'host': 'main-host', 'generation': pushed[-1]['generation'],
                       'digest': pushed[-1]['digest']})

    monkeypatch.setattr(hubreconcile, '_preflight', fake_preflight)
    monkeypatch.setattr(hubreconcile, 'push', fake_push)
    monkeypatch.setattr(hubreconcile, 'classify', lambda *a, **k: 'applied')
    monkeypatch.setattr(hubreconcile, 'sign', lambda raw, key: b'sig')
    ctx = {'repo': repo, 'issued_at': ISSUED, 'source_sha': 'b' * 40, 'signing_key': None,
           'ssh_key': None, 'env': {}, 'timeout': 20}
    entry = {'home': '/home/example', 'harnesses': list(ALL)}
    outcome = hubreconcile.reconcile_host(ctx, FakeStore(), 'main-host', entry, list(harnesses))
    return outcome, pushed


def test_an_mcp_v1_receiver_gets_managed_mcp(monkeypatch):
    outcome, pushed = run_reconcile(monkeypatch, ['mcp-v1'])
    assert outcome['status'] == 'applied' and 'notes' not in outcome
    assert set(pushed[0]['managed']['mcp']) == {'claude', 'codex'}
    assert set(outcome['mcp']) == {'claude', 'codex'} and 'splicedock' in outcome['mcp']['claude']


@pytest.mark.parametrize('features', [None, [], ['other'], 'mcp-v1'])
def test_an_older_receiver_gets_no_mcp_and_a_note(monkeypatch, features):
    outcome, pushed = run_reconcile(monkeypatch, features)
    assert outcome['status'] == 'applied'
    assert 'mcp' not in pushed[0]['managed']
    assert outcome['notes'] == ['receiver_upgrade_needed']
    assert 'mcp' not in outcome


def test_no_note_when_the_hub_has_nothing_to_send(monkeypatch):
    outcome, pushed = run_reconcile(monkeypatch, None, harnesses=('pi',))
    assert 'notes' not in outcome and 'mcp' not in outcome and 'mcp' not in pushed[0]['managed']


def test_a_malformed_source_fails_before_anything_is_sent(monkeypatch, tmp_path):
    (tmp_path / '.rulesync').mkdir()
    (tmp_path / '.rulesync' / 'mcp.jsonc').write_text('{')
    pushed = []
    for features in (None, ['mcp-v1']):
        with pytest.raises(HubError):
            outcome, pushed = run_reconcile(monkeypatch, features, repo=tmp_path)
    assert pushed == []
