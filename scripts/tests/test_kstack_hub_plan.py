"""`plan` runs the same signed preflight as reconcile, so it renders what an apply would really send."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_apply import protocol  # noqa: E402
from kstack_hub import __main__ as cli  # noqa: E402
from kstack_hub import reconcile as rec  # noqa: E402
from kstack_hub.push import PushResult  # noqa: E402
from kstack_hub.store import FileStore  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HOME = '/home/example'
ENTRY = {'home': HOME, 'harnesses': ['claude', 'codex', 'pi']}


def _status_reply(features):
    reply = {'ok': True, 'host': 'main-host', 'generation': 0, 'preflight': {'home': HOME}}
    if features is not None:
        reply['preflight']['features'] = features
    return reply


def _ctx():
    return {'repo': ROOT, 'issued_at': '2026-01-01T00:00:00Z', 'source_sha': 'a' * 40, 'signing_key': 'k',
            'ssh_key': 'k', 'env': {}, 'timeout': 20}


def _fake(monkeypatch, features, plan_reply=None, status_ok=True):
    seen = []

    def fake_push(entry, payload, key, env=None, timeout=None):
        header, _raw, _sig, _tar = protocol.decode(io.BytesIO(payload))
        seen.append(header)
        if header['op'] == 'status':
            return PushResult(_status_reply(features) if status_ok else None, None, '', 255 if not status_ok else 0)
        return PushResult(plan_reply or {'ok': True, 'host': 'main-host', 'plan': {'files': {}}}, None, '', 0)

    monkeypatch.setattr(rec, 'push', fake_push)
    monkeypatch.setattr(rec, 'sign', lambda raw, key: b'sig')
    return seen


def test_plan_runs_the_status_preflight_before_the_plan_op(monkeypatch):
    seen = _fake(monkeypatch, ['mcp-v1'])
    rec.plan_host(_ctx(), 'main-host', ENTRY, ['claude'])
    assert [h['op'] for h in seen] == ['status', 'plan']


def test_plan_with_mcp_v1_sends_and_lists_the_servers_per_harness(monkeypatch):
    seen = _fake(monkeypatch, ['mcp-v1'])
    out = rec.plan_host(_ctx(), 'main-host', ENTRY, ['claude', 'codex'])
    assert set(seen[1]['managed']['mcp']) == {'claude', 'codex'}
    assert set(out['hub']['mcp']) == {'claude', 'codex'}
    assert 'splicedock' in out['hub']['mcp']['claude']
    assert 'receiver_upgrade_needed' not in out['hub']['notes']
    assert out['hub']['features'] == ['mcp-v1']
    assert out['plan'] == {'files': {}}  # the receiver's own reply is kept as it was


@pytest.mark.parametrize('features', [None, [], ['other']])
def test_plan_for_an_older_receiver_sends_no_mcp_and_says_to_upgrade(monkeypatch, features):
    seen = _fake(monkeypatch, features)
    out = rec.plan_host(_ctx(), 'main-host', ENTRY, ['claude', 'codex'])
    assert 'mcp' not in seen[1]['managed']
    assert out['hub']['mcp'] == {}
    assert 'receiver_upgrade_needed' in out['hub']['notes']


def test_plan_has_no_upgrade_note_when_the_hub_has_no_servers_to_send(monkeypatch):
    _fake(monkeypatch, None)
    out = rec.plan_host(_ctx(), 'main-host', ENTRY, ['pi'])
    assert 'receiver_upgrade_needed' not in out['hub']['notes']


def test_plan_carries_the_hook_feature_gate_notes(monkeypatch):
    _fake(monkeypatch, ['mcp-v1'])
    out = rec.plan_host(_ctx(), 'main-host', ENTRY, ['claude', 'codex', 'pi'])
    # pi hooks need hooks-v2, which this fake receiver does not advertise
    assert any('pi' in note for note in out['hub']['notes'])


def test_plan_fails_clearly_when_the_preflight_fails(monkeypatch):
    _fake(monkeypatch, None, status_ok=False)
    with pytest.raises(rec.HostError):
        rec.plan_host(_ctx(), 'main-host', ENTRY, ['claude'])


def test_plan_rejects_a_host_that_reports_a_different_home(monkeypatch):
    _fake(monkeypatch, ['mcp-v1'])
    with pytest.raises(rec.HostError) as err:
        rec.plan_host(_ctx(), 'main-host', {**ENTRY, 'home': '/home/other'}, ['claude'])
    assert err.value.code == 'home_mismatch'


def test_preflight_without_a_store_records_nothing(monkeypatch):
    _fake(monkeypatch, ['mcp-v1'])
    reply = rec._preflight(_ctx(), None, 'main-host', ENTRY, {'host': 'main-host', 'home': HOME, 'harnesses': ['claude']})
    assert rec._features(reply) == ['mcp-v1']


def test_a_failed_preflight_without_a_store_still_raises_the_host_error(monkeypatch):
    _fake(monkeypatch, None, status_ok=False)
    with pytest.raises(rec.HostError):
        rec._preflight(_ctx(), None, 'main-host', ENTRY, {'host': 'main-host', 'home': HOME, 'harnesses': ['claude']})


def _host_key():
    import base64
    import struct
    blob = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes(32)
    return 'ssh-ed25519 ' + base64.b64encode(blob).decode()


def _cli_args(tmp_path):
    inventory = tmp_path / 'inventory.json'
    inventory.write_text(json.dumps({'version': 1, 'hosts': {'main-host': {
        'address': '10.0.0.10', 'port': 22, 'user': 'example', 'home': HOME,
        'harnesses': ['claude', 'codex'], 'host_key': _host_key()}}}))
    return ['plan', '--inventory', str(inventory), '--store', str(tmp_path / 'store'), '--host', 'main-host',
            '--source-sha', 'a' * 40, '--signing-key', 'sign-key-path', '--ssh-key', 'ssh-key-path']


def test_cli_plan_prints_the_mcp_summary_and_leaves_the_store_alone(tmp_path, monkeypatch, capsys):
    seen = _fake(monkeypatch, ['mcp-v1'])
    FileStore(tmp_path / 'store').set_subscription('main-host', ['claude', 'codex'])
    before = FileStore(tmp_path / 'store').get('main-host')
    assert cli.main(_cli_args(tmp_path)) == 0
    assert [h['op'] for h in seen] == ['status', 'plan']
    out = json.loads(capsys.readouterr().out)
    assert set(out['hub']['mcp']) == {'claude', 'codex'}
    assert FileStore(tmp_path / 'store').get('main-host') == before


def test_cli_plan_reports_an_unreachable_host_with_a_nonzero_exit(tmp_path, monkeypatch, capsys):
    _fake(monkeypatch, None, status_ok=False)
    FileStore(tmp_path / 'store').set_subscription('main-host', ['claude', 'codex'])
    assert cli.main(_cli_args(tmp_path)) == 1
    assert capsys.readouterr().err.strip()
