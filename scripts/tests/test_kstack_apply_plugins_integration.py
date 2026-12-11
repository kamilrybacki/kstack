"""Receiver-level plugin sync: plan op, post-commit executor and authoritative settings keys.

Every CLI is a stub on a private PATH that appends its argv to a log; nothing real is ever run.
"""
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, entry  # noqa: E402
from test_kstack_apply_integration import client as host_client  # noqa: F401,E402  (fixture)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs POSIX shell stubs; Windows covered separately")

MANIFEST = {
    'version': 1,
    'claude': {'marketplaces': {'mkt': {'repo': 'example/mkt'}},
               'plugins': {'a@mkt': {'enabled': True, 'version': '1.0.0', 'sha': ''}}},
    'npm': {'optimaizr': {'version': '0.10.1', 'bin': ['optimaizr']}},
}


@pytest.fixture
def client(host_client):
    """The shared signing client, defaulting to a valid (empty) bundle."""
    empty = archive([])

    def run(*args, **kwargs):
        kwargs.setdefault('bundle', empty)
        return host_client(*args, **kwargs)
    run.home, run.env, run.tmp = host_client.home, host_client.env, host_client.tmp
    return run


def stubs(client, names=('claude', 'codex', 'npm', 'node'), failing=()):
    """Create stub executables; returns (extra_env, log_path). PATH holds the stub dir only."""
    directory = client.tmp / 'stubs'
    directory.mkdir(exist_ok=True)
    log = client.tmp / 'argv.log'
    # Signature verification needs the real ssh-keygen; nothing else from the host PATH is reachable.
    keygen = shutil.which('ssh-keygen')
    if keygen and not (directory / 'ssh-keygen').exists():
        (directory / 'ssh-keygen').symlink_to(keygen)
    for name in names:
        code = 3 if name in failing else 0
        path = directory / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\nexit {code}\n')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return {'PATH': str(directory)}, log


def plugins(execute=True, manifest=None):
    return {'manifest': manifest if manifest is not None else MANIFEST, 'execute': execute}


def desired(plugins_value=None, settings=None):
    value = {'files': [], 'entries': {}, 'symlinks': []}
    if plugins_value is not None:
        value['plugins'] = plugins_value
    if settings is not None:
        value['settings'] = settings
    return value


def lines(log):
    return log.read_text().splitlines() if log.exists() else []


def test_plan_op_is_read_only_and_reports_argv(client):
    env, log = stubs(client)
    proc, result = client('plan', managed=desired(plugins()), extra_env=env)
    assert proc.returncode == 0, result
    steps = result['plan']['plugins']['plan']
    argv = [step['argv'] for step in steps]
    assert ['claude', 'plugin', 'marketplace', 'add', 'example/mkt'] in argv
    assert ['claude', 'plugin', 'install', 'a@mkt', '--scope', 'user'] in argv
    assert not lines(log)
    assert not (client.tmp / 'apply' / 'plugins.json').exists()
    assert not (client.tmp / 'apply' / 'current').exists()
    assert result['applied'] == {'written': [], 'merged': [], 'pruned': []}


def test_apply_runs_cli_steps_after_commit_in_order(client):
    env, log = stubs(client)
    proc, result = client(managed=desired(plugins()), extra_env=env)
    assert proc.returncode == 0, result
    report = result['applied']['plugins']
    assert report['execute'] and all(item['ok'] for item in report['results']) and report['drift'] == []
    seen = lines(log)
    assert seen.index('claude plugin marketplace add example/mkt') < seen.index('claude plugin install a@mkt --scope user')
    assert any(line.startswith('npm install') and 'optimaizr@0.10.1' in line for line in seen)
    state = json.loads((client.tmp / 'apply' / 'plugins.json').read_text())
    assert state['npm'] == {'optimaizr': '0.10.1'}


def test_execute_false_reports_only(client):
    env, log = stubs(client)
    proc, result = client(managed=desired(plugins(execute=False)), extra_env=env)
    assert proc.returncode == 0, result
    report = result['applied']['plugins']
    assert report['execute'] is False and report['results'] == [] and report['plan']
    assert not lines(log)
    assert not (client.tmp / 'apply' / 'plugins.json').exists()


def test_missing_cli_is_drift_not_failure(client):
    env, log = stubs(client, names=('npm', 'node'))
    proc, result = client(managed=desired(plugins()), extra_env=env)
    assert proc.returncode == 0, result
    kinds = {(item['harness'], item['kind']) for item in result['applied']['plugins']['drift']}
    assert ('claude', 'cli_missing') in kinds


def test_failing_step_is_step_failed_drift(client):
    env, log = stubs(client, failing=('claude',))
    proc, result = client(managed=desired(plugins()), extra_env=env)
    assert proc.returncode == 0, result
    drift = result['applied']['plugins']['drift']
    assert drift and all(item['kind'] in ('step_failed', 'cli_missing') for item in drift)
    assert any(item['kind'] == 'step_failed' for item in drift)


def test_plugins_persist_in_committed_manifest(client):
    env, _ = stubs(client)
    proc, result = client(managed=desired(plugins()), extra_env=env)
    assert proc.returncode == 0, result
    stored = [json.loads(path.read_text()) for path in (client.tmp / 'apply' / 'manifests').glob('*.json')]
    assert any(item.get('plugins', {}).get('manifest', {}).get('npm') for item in stored)


@pytest.mark.parametrize('bad', [
    {'manifest': dict(MANIFEST, installPath='/home/example/x'), 'execute': True},
    {'manifest': MANIFEST},
    {'manifest': MANIFEST, 'execute': 'yes'},
    {'manifest': {'version': 1, 'claude': {'marketplaces': {'m': {'repo': 'a/b; rm'}}, 'plugins': {}}}, 'execute': True},
    {'manifest': {'version': 1, 'claude': {'marketplaces': {'m': {'repo': 'a/b'}}, 'plugins': {'x@m': {'enabled': True, 'version': '1.0.0', 'sha': '', 'installPath': '/home/example'}}}}, 'execute': True},
])
def test_bad_plugins_block_is_rejected(client, bad):
    env, log = stubs(client)
    proc, result = client(managed=desired(bad), extra_env=env)
    assert proc.returncode != 0 and not result['ok']
    assert not lines(log)


def settings_file(client):
    return client.home / '.claude' / 'settings.json'


OLD = {'model': 'opus', 'theme': 'dark', 'permissions': {'allow': ['Read']},
       'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'old-hook'}]}]},
       'enabledPlugins': {'gone@mkt': True}}
KEYS = {'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'new-hook'}]}]},
        'enabledPlugins': {'a@mkt': True}}


def seed_settings(client):
    settings_file(client).parent.mkdir(parents=True, exist_ok=True)
    settings_file(client).write_text(json.dumps(OLD))


def test_keys_mode_replaces_only_listed_keys(client):
    seed_settings(client)
    managed = desired(settings={'claude': {'mode': 'keys', 'keys': KEYS}})
    proc, result = client(managed=managed)
    assert proc.returncode == 0, result
    data = json.loads(settings_file(client).read_text())
    assert data['model'] == 'opus' and data['theme'] == 'dark' and data['permissions'] == OLD['permissions']
    assert data['hooks'] == KEYS['hooks'] and data['enabledPlugins'] == KEYS['enabledPlugins']
    assert 'claude' in result['applied']['merged']
    proc, result = client(managed=managed, generation=2)
    assert proc.returncode == 0, result
    assert 'claude' not in result['applied']['merged']


def test_keys_mode_keeps_registry_entries(client):
    seed_settings(client)
    managed = desired(settings={'claude': {'mode': 'keys', 'keys': KEYS}})
    managed['entries'] = {'claude': [entry('registry-one', program='registry-tool')]}
    proc, result = client(managed=managed)
    assert proc.returncode == 0, result
    text = settings_file(client).read_text()
    data = json.loads(text)
    assert 'registry-tool' in text and 'new-hook' in text and 'old-hook' not in text
    assert data['model'] == 'opus'


def test_plan_op_reports_settings_and_removed_hooks_without_writing(client):
    seed_settings(client)
    before = settings_file(client).read_bytes()
    managed = desired(settings={'claude': {'mode': 'keys', 'keys': KEYS}})
    proc, result = client('plan', managed=managed)
    assert proc.returncode == 0, result
    report = result['plan']['settings']['claude']
    assert sorted(report['replaced_keys']) == ['enabledPlugins', 'hooks']
    assert report['hooks_removed'] == ['old-hook']
    assert settings_file(client).read_bytes() == before


def test_plan_applies_registry_entries_so_a_converged_host_reports_nothing(client):
    seed_settings(client)
    managed = desired(settings={'claude': {'mode': 'keys', 'keys': KEYS}})
    managed['entries'] = {'claude': [entry('registry-one', program='registry-tool')]}
    proc, result = client('plan', managed=managed)
    assert proc.returncode == 0, result
    first = result['plan']['settings']['claude']
    assert first['hooks_removed'] == ['old-hook']  # the registry hook is never listed as removed
    proc, result = client(managed=managed)
    assert proc.returncode == 0, result
    proc, result = client('plan', managed=managed, generation=2)
    assert proc.returncode == 0, result
    assert result['plan']['settings']['claude'] == {'replaced_keys': [], 'hooks_removed': []}


@pytest.mark.parametrize('settings', [
    {'claude': {'mode': 'keys', 'keys': {'permissions': {}}}},
    {'claude': {'mode': 'keys', 'keys': {}}},
    {'claude': {'mode': 'keys', 'keys': {'hooks': []}}},
    {'claude': {'mode': 'keys', 'keys': {'hooks': {}}, 'source': 'x'}},
    {'codex': {'mode': 'keys', 'keys': {'hooks': {}}}},
])
def test_keys_mode_validation(client, settings):
    seed_settings(client)
    before = settings_file(client).read_bytes()
    proc, result = client(managed=desired(settings=settings))
    assert proc.returncode != 0 and not result['ok']
    assert settings_file(client).read_bytes() == before


def test_status_op_still_accepted_with_plugins_header(client):
    proc, result = client('status', managed=desired(plugins()))
    assert proc.returncode == 0, result


# ---- status reports plugin drift from the committed manifest ----

CLAUDE_ONLY = {'version': 1, 'claude': {'marketplaces': {'mkt': {'repo': 'example/mkt'}},
                                        'plugins': {'a@mkt': {'enabled': True, 'version': '1.0.0', 'sha': ''}}}}


def seed_live_claude(client):
    root = client.home / '.claude'
    (root / 'plugins').mkdir(parents=True, exist_ok=True)
    (root / 'plugins/installed_plugins.json').write_text(json.dumps(
        {'version': 2, 'plugins': {'a@mkt': [{'scope': 'user', 'version': '1.0.0'}]}}))
    (root / 'plugins/known_marketplaces.json').write_text(json.dumps(
        {'mkt': {'source': {'source': 'github', 'repo': 'example/mkt'}}}))
    (root / 'settings.json').write_text(json.dumps({'enabledPlugins': {'a@mkt': True}}))


def test_status_without_committed_plugins_has_no_drift(client):
    env, _ = stubs(client)
    proc, result = client('status', extra_env=env)
    assert proc.returncode == 0, result
    assert result['plugins_drift'] == [] and result['plugins_execute'] is None


def test_status_after_apply_without_plugins_has_no_drift(client):
    env, _ = stubs(client)
    assert client(managed=desired(), extra_env=env)[0].returncode == 0
    proc, result = client('status', extra_env=env)
    assert result['plugins_drift'] == [] and result['plugins_execute'] is None


def test_status_reports_pending_steps_for_unconverged_host(client):
    env, log = stubs(client, failing=('claude',))
    assert client(managed=desired(plugins()), extra_env=env)[0].returncode == 0
    before = lines(log)
    proc, result = client('status', extra_env=env)
    assert proc.returncode == 0, result
    assert result['plugins_execute'] is True
    assert {item['kind'] for item in result['plugins_drift']} >= {'pending_step'}
    assert lines(log) == before  # status runs nothing


def test_status_is_clean_once_live_state_matches_manifest(client):
    env, _ = stubs(client)
    managed = desired(plugins(manifest=CLAUDE_ONLY))
    assert client(managed=managed, extra_env=env)[0].returncode == 0
    seed_live_claude(client)
    proc, result = client('status', extra_env=env)
    assert result['plugins_drift'] == [], result


def test_status_reports_missing_cli_as_drift(client):
    env, _ = stubs(client)
    assert client(managed=desired(plugins(manifest=CLAUDE_ONLY)), extra_env=env)[0].returncode == 0
    seed_live_claude(client)
    bare, _ = stubs(client, names=())
    (client.tmp / 'stubs' / 'claude').unlink()
    proc, result = client('status', extra_env=bare)
    assert {item['kind'] for item in result['plugins_drift']} == {'cli_missing'}


def test_status_reports_execute_false_flag(client):
    env, _ = stubs(client)
    assert client(managed=desired(plugins(execute=False, manifest=CLAUDE_ONLY)), extra_env=env)[0].returncode == 0
    proc, result = client('status', extra_env=env)
    assert result['plugins_execute'] is False and result['plugins_drift']
