"""Authoritative ownership: overwrite drift, prune exclusive dirs, keep backups. Fixtures only."""
import json

import pytest

from test_kstack_apply_integration import archive, client, entry  # noqa: F401  (client is a fixture)


def backups(client):
    root = client.tmp / 'apply' / 'backups'
    return [path.read_bytes() for path in root.rglob('*') if path.is_file()] if root.exists() else []


def managed(client, files, exclusive=None, settings=None):
    value = {'files': [{'source': source, 'target': str(client.home / target)} for source, target in files],
             'entries': {}, 'symlinks': []}
    if exclusive:
        value['exclusive'] = [str(client.home / name) for name in exclusive]
    if settings:
        value['settings'] = settings
    return value


def test_drift_in_owned_file_is_overwritten_and_recoverable(client):
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', 'tool')])
    proc, result = client(bundle=bundle, managed=desired, generation=1)
    assert proc.returncode == 0, result
    (client.home / 'tool').write_bytes(b'manual edit')
    proc, result = client(bundle=bundle, managed=desired, generation=2)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'hub bytes'
    assert b'manual edit' in backups(client)


def test_exclusive_dir_prunes_extra_files_recursively_and_keeps_them_recoverable(client):
    root = client.home / '.local/share/alpha'
    (root / 'nested').mkdir(parents=True)
    (root / 'stray').write_bytes(b'stray bytes')
    (root / 'nested' / 'deep').write_bytes(b'deep bytes')
    (root / 'dangling').symlink_to(client.home / 'nowhere')
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/alpha/keep')], exclusive=['.local/share/alpha'])
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode == 0, result
    assert (root / 'keep').read_bytes() == b'hub bytes'
    assert not (root / 'stray').exists() and not (root / 'nested' / 'deep').exists()
    assert not (root / 'dangling').is_symlink()
    assert {b'stray bytes', b'deep bytes'} <= set(backups(client))
    assert str(root / 'stray') in result['applied']['pruned']


def test_exclusive_dir_leaves_harness_credentials_alone(client):
    harness = client.home / '.local/share/harness'
    (harness / 'skills').mkdir(parents=True)
    (harness / 'skills' / 'stale').write_bytes(b'stale')
    (harness / 'auth.json').write_bytes(b'{"token":"fake"}')
    (harness / 'sessions').mkdir()
    (harness / 'sessions' / 'one').write_bytes(b'history')
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/harness/skills/new')], exclusive=['.local/share/harness/skills'])
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode == 0, result
    assert not (harness / 'skills' / 'stale').exists()
    assert (harness / 'auth.json').read_bytes() == b'{"token":"fake"}'
    assert (harness / 'sessions' / 'one').read_bytes() == b'history'


def test_exclusive_dir_refuses_symlinked_directory(client):
    root = client.home / '.local/share/alpha'
    root.mkdir(parents=True)
    outside = client.home / 'outside'
    outside.mkdir()
    (outside / 'precious').write_bytes(b'precious')
    (root / 'link').symlink_to(outside)
    desired = managed(client, [('payload', '.local/share/alpha/keep')], exclusive=['.local/share/alpha'])
    proc, result = client(bundle=archive([('payload', 'file', b'x')]), managed=desired)
    assert proc.returncode != 0 and not result['ok']
    assert (outside / 'precious').read_bytes() == b'precious'
    assert not (root / 'keep').exists()


@pytest.mark.parametrize('target', ['.pi/agent', '.pi/agent/extensions', '.claude', '.local', '.local/share'])
def test_exclusive_dir_refuses_roots_and_harness_settings_parents(client, target):
    (client.home / target).mkdir(parents=True, exist_ok=True)
    (client.home / target / 'auth.json').write_bytes(b'{"token":"fake"}')
    desired = managed(client, [('payload', '.local/share/alpha/keep')], exclusive=[target])
    proc, result = client(bundle=archive([('payload', 'file', b'x')]), managed=desired)
    assert proc.returncode != 0 and not result['ok']
    assert (client.home / target / 'auth.json').read_bytes() == b'{"token":"fake"}'


def test_exclusive_state_persists_for_a_later_apply_without_the_key(client):
    root = client.home / '.local/share/alpha'
    bundle = archive([('payload', 'file', b'x')])
    desired = managed(client, [('payload', '.local/share/alpha/keep')], exclusive=['.local/share/alpha'])
    assert client(bundle=bundle, managed=desired, generation=1)[0].returncode == 0
    (root / 'stray').write_bytes(b'late stray')
    proc, result = client(bundle=bundle, managed=desired, generation=2)
    assert proc.returncode == 0, result
    assert not (root / 'stray').exists()


def test_merge_settings_mode_preserves_unmanaged_json(client):
    settings = client.home / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text('{"user":true,"hooks":{"Stop":[{"hooks":[{"type":"command","command":"mine"}]}]}}')
    desired = managed(client, [])
    desired['entries'] = {'claude': [entry()]}
    proc, result = client(bundle=archive([]), managed=desired)
    assert proc.returncode == 0, result
    value = json.loads(settings.read_text())
    assert value['user'] is True and 'mine' in settings.read_text()


def test_authoritative_settings_replace_the_file_and_keep_the_old_one(client):
    settings = client.home / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text('{"removed_by_hub":true,"hooks":{"Stop":[{"hooks":[{"type":"command","command":"mine"}]}]}}')
    canonical = json.dumps({'kept': 1}).encode()
    desired = managed(client, [], settings={'claude': {'mode': 'authoritative', 'source': 'settings/claude.json'}})
    desired['entries'] = {'claude': [entry()]}
    proc, result = client(bundle=archive([('settings/claude.json', 'file', canonical)]), managed=desired)
    assert proc.returncode == 0, result
    value = json.loads(settings.read_text())
    assert value['kept'] == 1 and 'removed_by_hub' not in value
    assert 'mine' not in settings.read_text() and 'hooks' in value
    assert any(b'removed_by_hub' in data for data in backups(client))


def test_authoritative_settings_refuse_unsupported_harness_and_missing_source(client):
    for harness, source in (('pi', 'a'), ('claude', 'absent')):
        desired = managed(client, [], settings={harness: {'mode': 'authoritative', 'source': source}})
        proc, result = client(bundle=archive([('a', 'file', b'{}')]), managed=desired)
        assert proc.returncode != 0 and not result['ok']


def test_status_reports_drift_without_changing_anything(client):
    root = client.home / '.local/share/alpha'
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/alpha/keep')], exclusive=['.local/share/alpha'])
    assert client(bundle=bundle, managed=desired, generation=1)[0].returncode == 0
    proc, result = client(op='status', generation=1, bundle=archive([]), managed={'files': [], 'entries': {}, 'symlinks': []})
    assert proc.returncode == 0 and result['drift'] == []
    (root / 'keep').write_bytes(b'edited')
    (root / 'stray').write_bytes(b'stray')
    proc, result = client(op='status', generation=1, bundle=archive([]), managed={'files': [], 'entries': {}, 'symlinks': []})
    assert result['drift'] == sorted([str(root / 'keep'), str(root / 'stray')])
    assert (root / 'keep').read_bytes() == b'edited' and (root / 'stray').exists()


def test_status_reports_mode_drift(client):
    bundle = archive([('payload', 'file', b'x')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    (client.home / 'tool').chmod(0o777)
    _, result = client(op='status', generation=1, bundle=archive([]), managed={'files': [], 'entries': {}, 'symlinks': []})
    assert result['drift'] == [str(client.home / 'tool')]
