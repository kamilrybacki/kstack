"""Authoritative ownership: overwrite drift, prune exclusive dirs, keep backups. Fixtures only."""
import errno
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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
    root = client.home / '.local/share/kstack/alpha'
    (root / 'nested').mkdir(parents=True)
    (root / 'stray').write_bytes(b'stray bytes')
    (root / 'nested' / 'deep').write_bytes(b'deep bytes')
    (root / 'dangling').symlink_to(client.home / 'nowhere')
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/kstack/alpha/keep')], exclusive=['.local/share/kstack/alpha'])
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode == 0, result
    assert (root / 'keep').read_bytes() == b'hub bytes'
    assert not (root / 'stray').exists() and not (root / 'nested' / 'deep').exists()
    assert not (root / 'dangling').is_symlink()
    assert {b'stray bytes', b'deep bytes'} <= set(backups(client))
    assert str(root / 'stray') in result['applied']['pruned']


def test_exclusive_dir_leaves_harness_credentials_alone(client):
    harness = client.home / '.local/share/kstack/harness'
    (harness / 'skills').mkdir(parents=True)
    (harness / 'skills' / 'stale').write_bytes(b'stale')
    (harness / 'auth.json').write_bytes(b'{"token":"fake"}')
    (harness / 'sessions').mkdir()
    (harness / 'sessions' / 'one').write_bytes(b'history')
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/kstack/harness/skills/new')], exclusive=['.local/share/kstack/harness/skills'])
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode == 0, result
    assert not (harness / 'skills' / 'stale').exists()
    assert (harness / 'auth.json').read_bytes() == b'{"token":"fake"}'
    assert (harness / 'sessions' / 'one').read_bytes() == b'history'


def test_exclusive_dir_refuses_symlinked_directory(client):
    root = client.home / '.local/share/kstack/alpha'
    root.mkdir(parents=True)
    outside = client.home / 'outside'
    outside.mkdir()
    (outside / 'precious').write_bytes(b'precious')
    (root / 'link').symlink_to(outside)
    desired = managed(client, [('payload', '.local/share/kstack/alpha/keep')], exclusive=['.local/share/kstack/alpha'])
    proc, result = client(bundle=archive([('payload', 'file', b'x')]), managed=desired)
    assert proc.returncode != 0 and not result['ok']
    assert (outside / 'precious').read_bytes() == b'precious'
    assert not (root / 'keep').exists()


@pytest.mark.parametrize('target,reason', [
    ('.pi/agent', 'target overlaps harness settings'),
    ('.pi/agent/extensions', 'target overlaps harness settings'),
    ('.claude', 'target overlaps harness settings'),
    ('.local', 'exclusive directory contains a protected path'),
    ('.local/share', 'exclusive directory contains a protected path'),
])
def test_exclusive_dir_refuses_roots_and_harness_settings_parents(client, target, reason):
    (client.home / target).mkdir(parents=True, exist_ok=True)
    (client.home / target / 'auth.json').write_bytes(b'{"token":"fake"}')
    desired = managed(client, [('payload', '.local/share/kstack/alpha/keep')], exclusive=[target])
    proc, result = client(bundle=archive([('payload', 'file', b'x')]), managed=desired)
    assert proc.returncode != 0 and not result['ok']
    assert result['error']['message'] == reason
    assert (client.home / target / 'auth.json').read_bytes() == b'{"token":"fake"}'


def test_an_old_format_header_without_the_exclusive_key_grants_no_prune(client):
    root = client.home / '.local/share/kstack/alpha'
    bundle = archive([('payload', 'file', b'x')])
    targets = [('payload', '.local/share/kstack/alpha/keep')]
    with_key = managed(client, targets, exclusive=['.local/share/kstack/alpha'])
    assert client(bundle=bundle, managed=with_key, generation=1)[0].returncode == 0
    (root / 'stray').write_bytes(b'late stray')
    old_format = managed(client, targets)
    assert 'exclusive' not in old_format
    proc, result = client(bundle=bundle, managed=old_format, generation=2)
    assert proc.returncode == 0, result
    assert (root / 'stray').read_bytes() == b'late stray'
    assert client(bundle=bundle, managed=with_key, generation=3)[0].returncode == 0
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
    root = client.home / '.local/share/kstack/alpha'
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/kstack/alpha/keep')], exclusive=['.local/share/kstack/alpha'])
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


def tx_dirs(client):
    root = client.tmp / 'apply' / 'backups'
    return sorted(path.name for path in root.iterdir()) if root.exists() else []


def journal_ids(client):
    lines = (client.tmp / 'apply' / 'journal.jsonl').read_text().splitlines()
    return [json.loads(line)['id'] for line in lines if line.strip()]


def apply_versions(client, count, start=1, **options):
    for number in range(start, start + count):
        content = f'version {number}'.encode()
        proc, result = client(bundle=archive([('payload', 'file', content)]), managed=managed(client, [('payload', 'tool')]),
                              generation=number, **options)
        assert proc.returncode == 0, result


def test_retention_keeps_the_newest_five_transaction_backups_by_default(client):
    apply_versions(client, 7)
    ids = journal_ids(client)
    assert len(ids) == 7
    assert tx_dirs(client) == sorted(ids[-5:])


def test_retention_is_configurable_and_never_drops_below_one(client):
    config = client.tmp / 'config' / 'kstack' / 'env'
    config.write_text(config.read_text() + 'KSTACK_BACKUP_KEEP=0\n')
    apply_versions(client, 3)
    assert tx_dirs(client) == sorted(journal_ids(client)[-1:])
    config.write_text(config.read_text().replace('KSTACK_BACKUP_KEEP=0', 'KSTACK_BACKUP_KEEP=2'))
    apply_versions(client, 1, start=4)
    assert tx_dirs(client) == sorted(journal_ids(client)[-2:])


def test_retention_with_keep_one_spares_a_pending_uncommitted_backup_and_settles_a_committed_one(client):
    from kstack_apply import core
    config = client.tmp / 'config' / 'kstack' / 'env'
    config.write_text(config.read_text() + 'KSTACK_BACKUP_KEEP=1\n')
    apply_versions(client, 3)
    state = client.tmp / 'apply'
    ids = journal_ids(client)
    assert tx_dirs(client) == [ids[-1]]
    cfg = core.Config(dict(client.env))
    # Crash image 1: an uncommitted transaction owns a backup directory named by pending.json.
    (state / 'backups' / 'uncommitted').mkdir()
    (state / 'backups' / 'uncommitted' / 'x').write_bytes(b'bytes')
    (state / 'backups' / 'stale').mkdir()
    (state / 'pending.json').write_text(json.dumps({'id': 'uncommitted'}))
    core.prune_backups(cfg)
    assert tx_dirs(client) == sorted([ids[-1], 'uncommitted'])
    # Crash image 2: the pending transaction is already journaled; settling drops it and only the newest stays.
    (state / 'pending.json').write_text((state / 'journal.jsonl').read_text().splitlines()[-1])
    core.prune_backups(cfg)
    assert tx_dirs(client) == [ids[-1]] and not (state / 'pending.json').exists()


def test_recover_restores_the_previous_state_and_journals_local_edits_first(client):
    apply_versions(client, 2)
    (client.home / 'tool').write_bytes(b'local edit')
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 1'
    assert b'local edit' in backups(client)
    ids = journal_ids(client)
    last = json.loads((client.tmp / 'apply' / 'journal.jsonl').read_text().splitlines()[-1])
    assert last['op'] == 'recover' and last['id'] == ids[-1]
    # A second recover with nothing new is a no-op.
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 1'
    assert journal_ids(client) == ids


def test_rollback_with_a_local_edit_snapshots_it_instead_of_refusing(client):
    first = archive([('payload', 'file', b'version 1')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    second = archive([('payload', 'file', b'version 2')])
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    (client.home / 'tool').write_bytes(b'local edit')
    proc, result = client('rollback', bundle=first, managed=desired, generation=3)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 1'
    assert b'local edit' in backups(client)


def test_backup_listing_reports_retained_transactions(client):
    apply_versions(client, 2)
    env = dict(client.env, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    proc = subprocess.run([sys.executable, '-m', 'kstack_apply.backups'], capture_output=True, env=env, text=True)
    assert proc.returncode == 0, proc.stderr
    listing = json.loads(proc.stdout)['backups']
    assert [item['id'] for item in listing] == journal_ids(client)[::-1]
    newest = listing[0]
    assert newest['generation'] == 2 and newest['op'] == 'apply' and newest['digest'].startswith('sha256:')
    assert str(client.home / 'tool') in newest['paths'] and newest['time']


def test_a_journaled_commit_with_a_surviving_pending_file_is_recovered_as_committed(client):
    config = client.tmp / 'config' / 'kstack' / 'env'
    config.write_text(config.read_text() + 'KSTACK_BACKUP_KEEP=2\n')
    apply_versions(client, 2)
    state = client.tmp / 'apply'
    last = json.loads((state / 'journal.jsonl').read_text().splitlines()[-1])
    # Crash image: the commit is journaled but the pending file survived.
    (state / 'pending.json').write_text(json.dumps(last))
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    newest = json.loads((state / 'journal.jsonl').read_text().splitlines()[-1])
    # Settled as committed, then restored by a journaled recover: not undone as an aborted tx.
    assert newest['op'] == 'recover' and newest['recovers'] == last['id']
    assert (client.home / 'tool').read_bytes() == b'version 1'
    assert not (state / 'pending.json').exists()
    assert last['id'] in tx_dirs(client)


def test_a_crash_after_the_recover_commit_does_not_undo_the_restore(client):
    apply_versions(client, 2)
    assert client('recover', unsigned=True)[0].returncode == 0
    state = client.tmp / 'apply'
    ids = journal_ids(client)
    # Crash image: the recover transaction is journaled, its pending file was never removed.
    (state / 'pending.json').write_text((state / 'journal.jsonl').read_text().splitlines()[-1])
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 1'
    assert journal_ids(client) == ids and not (state / 'pending.json').exists()


def test_status_reports_the_committed_generation_apart_from_the_reserved_one(client):
    bundle = archive([('payload', 'file', b'v1')])
    desired = managed(client, [('payload', 'tool')])
    proc, result = client(bundle=bundle, managed=desired, generation=1)
    assert proc.returncode == 0, result
    # An interrupted repair reserves generation 2 without committing anything.
    (client.tmp / 'apply' / 'generation').write_text('2')
    proc, status = client(op='status', generation=0)
    assert proc.returncode == 0, status
    assert status['generation'] == 2
    assert status['committed_generation'] == 1
    assert status['digest'] == result['digest']


def test_status_before_any_commit_reports_committed_generation_zero(client):
    proc, status = client(op='status', generation=0)
    assert proc.returncode == 0, status
    assert status['committed_generation'] == 0


def releases(client):
    root = client.tmp / 'apply' / 'releases'
    return sorted(path.name for path in root.iterdir()) if root.exists() else []


def test_a_same_digest_repair_keeps_the_last_good_release(client):
    apply_versions(client, 2)
    state = client.tmp / 'apply'
    before = (state / 'last-good').read_text()
    assert before.strip() and before != (state / 'active').read_text()
    (client.home / 'tool').write_bytes(b'manual edit')
    proc, result = client(bundle=archive([('payload', 'file', b'version 2')]),
                          managed=managed(client, [('payload', 'tool')]), generation=3)
    assert proc.returncode == 0, result
    assert (state / 'last-good').read_text() == before
    assert len(releases(client)) == 2
    # Recover restores the metadata of the repair; it must not name a deleted release.
    proc, recovered = client(op='recover', generation=0, unsigned=True)
    assert proc.returncode == 0, recovered
    last_good = (state / 'last-good').read_text().strip()
    assert not last_good or (state / 'releases' / ('sha256-' + last_good.split(':')[1])).is_dir()


def test_gc_keeps_releases_and_manifests_referenced_by_retained_transactions(client):
    state = client.tmp / 'apply'
    apply_versions(client, 3)
    assert len(releases(client)) == 3
    assert len(list((state / 'manifests').iterdir())) == 3


def test_a_policy_only_change_keeps_the_earlier_signed_manifest(client):
    state = client.tmp / 'apply'
    bundle = archive([('payload', 'file', b'same bytes')])
    first = managed(client, [('payload', 'one')])
    second = managed(client, [('payload', 'two')])
    assert client(bundle=bundle, managed=first, generation=1)[0].returncode == 0
    assert client(bundle=bundle, managed=second, generation=2)[0].returncode == 0
    assert len(list((state / 'manifests').iterdir())) == 2


PROTECTED = ['.ssh/authorized_keys', '.claude/.credentials.json', '.claude/projects/session.jsonl', '.codex/auth.json',
             '.codex/sessions/one', '.claude.json', '.gemini/oauth_creds.json', '.pi/agent/auth.json']


@pytest.mark.parametrize('target', PROTECTED)
def test_protected_credential_and_session_paths_refuse_file_mappings(client, target):
    path = client.home / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'fake secret')
    desired = managed(client, [('payload', target)])
    proc, result = client(bundle=archive([('payload', 'file', b'hub')]), managed=desired)
    assert proc.returncode != 0 and result['error']['code'] == 'invalid_request'
    assert path.read_bytes() == b'fake secret'


@pytest.mark.parametrize('root', ['.ssh', '.claude/projects', '.codex/sessions', '.claude', '.codex', '.gemini/tmp',
                                  '.local/share/opencode', '.config/anything', 'Documents/notes', '.local/state/kstack-x'])
def test_exclusive_roots_must_be_approved_and_unprotected(client, root):
    directory = client.home / root
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'precious').write_bytes(b'keep')
    desired = managed(client, [('payload', root + '/new')], exclusive=[root])
    proc, result = client(bundle=archive([('payload', 'file', b'hub')]), managed=desired)
    assert proc.returncode != 0 and result['error']['code'] == 'invalid_request'
    assert (directory / 'precious').read_bytes() == b'keep'
    assert not (directory / 'new').exists()


def test_exclusive_root_under_an_approved_install_root_is_accepted(client):
    root = client.home / '.claude/skills'
    root.mkdir(parents=True)
    (root / 'stale').write_bytes(b'stale')
    desired = managed(client, [('payload', '.claude/skills/new')], exclusive=['.claude/skills'])
    proc, result = client(bundle=archive([('payload', 'file', b'hub')]), managed=desired)
    assert proc.returncode == 0, result
    assert not (root / 'stale').exists() and (root / 'new').read_bytes() == b'hub'


@pytest.mark.parametrize('kind', ['files', 'symlinks'])
def test_an_unowned_symlink_at_the_target_is_refused_for_both_mapping_kinds(client, kind):
    bundle = archive([('payload', 'file', b'hub bytes')])
    elsewhere = client.home / 'elsewhere'
    elsewhere.write_bytes(b'other')
    target = client.home / 'tool'
    target.symlink_to(elsewhere)
    desired = {'files': [], 'symlinks': [], 'entries': {}}
    desired[kind] = [{'source': 'payload', 'target': str(target)}]
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode != 0 and result['error']['code'] == 'invalid_request'
    assert target.is_symlink() and target.resolve() == elsewhere.resolve()
    assert elsewhere.read_bytes() == b'other'


def test_a_directory_symlink_cannot_be_installed_under_an_exclusive_root(client):
    bundle = archive([('tree', b'5', ''), ('tree/inner', 'file', b'x')])
    root = client.home / '.local/share/kstack/alpha'
    root.mkdir(parents=True)
    desired = managed(client, [], exclusive=['.local/share/kstack/alpha'])
    desired['symlinks'] = [{'source': 'tree', 'target': str(root / 'link')}]
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode != 0 and result['error']['code'] == 'invalid_request'
    assert not (root / 'link').exists() and not (root / 'link').is_symlink()


def status(client):
    return client(op='status', generation=1, bundle=archive([]), managed={'files': [], 'entries': {}, 'symlinks': []})


def test_status_reports_a_missing_active_release_or_manifest_as_unhealthy(client):
    bundle = archive([('payload', 'file', b'hub bytes')])
    assert client(bundle=bundle, managed=managed(client, [('payload', 'tool')]))[0].returncode == 0
    assert status(client)[1]['drift'] == []
    release = next((client.tmp / 'apply' / 'releases').iterdir())
    manifest = next((client.tmp / 'apply' / 'manifests').iterdir())
    saved = manifest.read_bytes()
    manifest.unlink()
    assert status(client)[1]['drift'] != []
    manifest.write_bytes(saved)
    assert status(client)[1]['drift'] == []
    import shutil
    shutil.rmtree(release)
    assert status(client)[1]['drift'] != []


def test_a_same_digest_apply_repairs_a_modified_cached_release(client):
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=bundle, managed=desired, generation=1)[0].returncode == 0
    release = next((client.tmp / 'apply' / 'releases').iterdir())
    (release / 'payload').write_bytes(b'tampered')
    (release / 'extra').write_bytes(b'planted')
    proc, result = client(bundle=bundle, managed=desired, generation=2)
    assert proc.returncode == 0, result
    assert (release / 'payload').read_bytes() == b'hub bytes' and not (release / 'extra').exists()
    assert (client.home / 'tool').read_bytes() == b'hub bytes'


def test_drift_scan_is_bounded_by_one_shared_budget_and_reports_incomplete(client):
    from kstack_apply import core, storage
    roots = ['.local/share/kstack/a', '.local/share/kstack/b']
    for name in roots:
        (client.home / name).mkdir(parents=True)
        for index in range(4):
            (client.home / name / f'f{index}').write_bytes(b'x')
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', '.local/share/kstack/a/keep')], exclusive=roots)
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    (client.home / roots[0] / 'f9').write_bytes(b'x')
    (client.home / roots[1] / 'f9').write_bytes(b'x')
    cfg = core.Config(dict(client.env))
    old, active = core.inventory(cfg), storage.read_pointer(cfg.state / 'current')
    found, incomplete = core.drift(cfg, old, active, limit=100)
    assert incomplete is False and len(found) == 2
    found, incomplete = core.drift(cfg, old, active, limit=1)
    assert incomplete is True
    # One manifest entry plus two scanned entries: the budget trips inside the first root.
    found, incomplete = core.drift(cfg, old, active, limit=3)
    assert incomplete is True and len(found) < 2


def test_exclusive_scan_streams_entries_and_stops_at_the_budget(tmp_path, monkeypatch):
    from kstack_apply import core
    root = tmp_path / 'root'
    root.mkdir()
    for index in range(50):
        (root / f'f{index}').write_bytes(b'x')
    consumed = []
    real = core.os.scandir

    class Counting:
        def __init__(self, path):
            self.inner = real(path)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.inner.close()

        def __iter__(self):
            for entry in self.inner:
                consumed.append(entry.name)
                yield entry
    monkeypatch.setattr(core.os, 'scandir', Counting)
    with pytest.raises(core.BudgetExceeded):
        core.exclusive_extras(root, set(), budget=[3])
    assert len(consumed) == 4
    assert core.exclusive_extras(root, set(), limit=100) == sorted(root / f'f{i}' for i in range(50))


def test_drift_compares_large_files_in_chunks(client):
    from kstack_apply import core, storage
    data = b'a' * (3 * 1024 * 1024)
    bundle = archive([('payload', 'file', data)])
    assert client(bundle=bundle, managed=managed(client, [('payload', 'tool')]))[0].returncode == 0
    assert status(client)[1]['drift'] == []
    (client.home / 'tool').write_bytes(data[:-1] + b'b')
    assert status(client)[1]['drift'] == [str(client.home / 'tool')]
    cfg = core.Config(dict(client.env))
    old, active = core.inventory(cfg), storage.read_pointer(cfg.state / 'current')
    _, incomplete = core.drift(cfg, old, active, byte_limit=1024)
    assert incomplete is True


def test_rollback_into_an_exclusive_root_deletes_current_extras(client):
    root = '.local/share/kstack/alpha'
    first = archive([('payload', 'file', b'one')])
    second = archive([('payload', 'file', b'two')])
    one = managed(client, [('payload', root + '/a')], exclusive=[root])
    two = managed(client, [('payload', root + '/b')], exclusive=[root])
    assert client(bundle=first, managed=one, generation=1)[0].returncode == 0
    assert client(bundle=second, managed=two, generation=2)[0].returncode == 0
    (client.home / root / 'stray').write_bytes(b'stray bytes')
    proc, result = client('rollback', bundle=first, managed=one, generation=3)
    assert proc.returncode == 0, result
    assert sorted(path.name for path in (client.home / root).iterdir()) == ['a']
    assert b'stray bytes' in backups(client)


def keep_one(client):
    config = client.tmp / 'config' / 'kstack' / 'env'
    config.write_text(config.read_text() + 'KSTACK_BACKUP_KEEP=1\n')


def test_rollback_works_when_only_the_newest_transaction_backup_is_kept(client):
    keep_one(client)
    apply_versions(client, 3)
    assert len(tx_dirs(client)) == 1
    previous = archive([('payload', 'file', b'version 2')])
    proc, result = client('rollback', bundle=previous, managed=managed(client, [('payload', 'tool')]), generation=4)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 2'


def test_recover_works_when_only_the_newest_transaction_backup_is_kept(client):
    keep_one(client)
    apply_versions(client, 3)
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 2'


def test_missing_backup_bytes_give_a_protocol_error_without_mutation(client):
    apply_versions(client, 2)
    import shutil
    shutil.rmtree(client.tmp / 'apply' / 'backups')
    (client.home / 'tool').write_bytes(b'local edit')
    journal = (client.tmp / 'apply' / 'journal.jsonl').read_bytes()
    proc, result = client('recover', unsigned=True)
    assert proc.returncode != 0
    assert result['error']['code'] == 'invalid_request'
    assert 'Traceback' not in proc.stderr.decode() if isinstance(proc.stderr, bytes) else 'Traceback' not in proc.stderr
    assert (client.home / 'tool').read_bytes() == b'local edit'
    assert (client.tmp / 'apply' / 'journal.jsonl').read_bytes() == journal
    assert not (client.tmp / 'apply' / 'pending.json').exists()


def test_rollback_with_missing_backup_bytes_is_a_protocol_error_without_mutation(client):
    first = archive([('payload', 'file', b'version 1')])
    second = archive([('payload', 'file', b'version 2')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    state = client.tmp / 'apply'
    inventory_backup(client).unlink()
    watched = ('inventory.json', 'generation', 'journal.jsonl')

    def snapshot():
        files = {name: (state / name).read_bytes() if (state / name).exists() else None for name in watched}
        return files, os.readlink(state / 'current')
    before = snapshot()
    home = (client.home / 'tool').read_bytes()
    proc, result = client('rollback', bundle=first, managed=desired, generation=3)
    assert proc.returncode != 0 and not result['ok']
    assert result['error']['code'] == 'invalid_request'
    assert snapshot() == before
    assert (client.home / 'tool').read_bytes() == home
    assert not (state / 'pending.json').exists()


def test_a_fifo_in_the_cached_release_is_damage_and_never_stalls(client):
    import os
    import shutil
    bundle = archive([('payload', 'file', b'hub bytes')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=bundle, managed=desired, generation=1)[0].returncode == 0
    release = next((client.tmp / 'apply' / 'releases').iterdir())
    (release / 'payload').unlink()
    os.mkfifo(release / 'payload')
    os.mkfifo(release / 'extra')
    proc, result = client(op='status', generation=1, bundle=archive([]), managed={'files': [], 'entries': {}, 'symlinks': []}, timeout=20)
    assert proc.returncode == 0 and result['drift'] != []
    proc, result = client(bundle=bundle, managed=desired, generation=2, timeout=20)
    assert proc.returncode == 0, result
    assert (release / 'payload').read_bytes() == b'hub bytes' and not (release / 'extra').exists()
    shutil.rmtree(client.tmp / 'apply' / 'releases', ignore_errors=True)


def _release_pair(tmp_path):
    releases = tmp_path / 'releases'
    (releases / 'sha256-aa').mkdir(parents=True)
    (releases / 'sha256-aa' / 'payload').write_bytes(b'old')
    temporary = releases / '.extract-new'
    temporary.mkdir()
    (temporary / 'payload').write_bytes(b'new')
    return releases, releases / 'sha256-aa', temporary


def test_cache_repair_exchanges_atomically_and_survives_an_interruption(tmp_path, monkeypatch):
    import shutil
    from kstack_apply import core
    releases, release, temporary = _release_pair(tmp_path)
    seen = []
    real = core.exchange_directories

    def exchange(first, second):
        real(first, second)
        seen.append((release / 'payload').read_bytes())
        raise KeyboardInterrupt()
    monkeypatch.setattr(core, 'exchange_directories', exchange)
    with pytest.raises(KeyboardInterrupt):
        core.replace_release(release, temporary, releases)
    assert (release / 'payload').read_bytes() == b'new' and seen == [b'new']
    shutil.rmtree(temporary)


def test_cache_repair_fallback_is_restored_after_an_interruption(tmp_path, monkeypatch):
    from kstack_apply import core
    releases, release, temporary = _release_pair(tmp_path)

    def unsupported(first, second):
        raise OSError(errno.ENOSYS, 'no renameat2')
    monkeypatch.setattr(core, 'exchange_directories', unsupported)
    real, calls = core.os.replace, []

    def replace(source, target, *args, **kwargs):
        calls.append(source)
        if len(calls) == 2:
            raise KeyboardInterrupt()
        return real(source, target, *args, **kwargs)
    monkeypatch.setattr(core.os, 'replace', replace)
    with pytest.raises(KeyboardInterrupt):
        core.replace_release(release, temporary, releases)
    monkeypatch.setattr(core.os, 'replace', real)
    # The fallback now restores the parked release itself, so no run ever sees it missing.
    assert (release / 'payload').read_bytes() == b'old'
    core.recover_releases(releases)
    assert (release / 'payload').read_bytes() == b'old'
    assert not [path for path in releases.iterdir() if path.name.startswith('.stale-')]


def test_gc_pins_the_last_good_release_saved_in_a_retained_backup(client):
    config = client.tmp / 'config' / 'kstack' / 'env'
    config.write_text(config.read_text() + 'KSTACK_BACKUP_KEEP=1\n')
    apply_versions(client, 3)
    state = client.tmp / 'apply'
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    for name in ('active', 'last-good'):
        digest = (state / name).read_text().strip()
        assert digest and (state / 'releases' / digest.replace(':', '-')).is_dir(), name


def test_legacy_digest_keyed_manifest_survives_gc_and_serves_rollback(client):
    first = archive([('payload', 'file', b'version 1')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    state = client.tmp / 'apply'
    release_name = (state / 'active').read_text().strip().replace(':', '-')
    keyed = next((state / 'manifests').iterdir())
    legacy = state / 'manifests' / f'{release_name}.json'
    keyed.rename(legacy)
    second = archive([('payload', 'file', b'version 2')])
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    third = archive([('payload', 'file', b'version 3')])
    assert client(bundle=third, managed=desired, generation=3)[0].returncode == 0
    assert legacy.exists()
    proc, result = client('rollback', bundle=first, managed=desired, generation=4)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'version 1'


def test_rollback_between_two_policies_of_one_digest_needs_the_exact_before_identity(client):
    shared = archive([('payload', 'file', b'shared bytes')])
    other = archive([('payload', 'file', b'other bytes')])
    first = managed(client, [('payload', 'tool')])
    second = managed(client, [('payload', 'tool2')])
    assert client(bundle=shared, managed=first, generation=1)[0].returncode == 0
    assert client(bundle=shared, managed=second, generation=2)[0].returncode == 0
    assert client(bundle=other, managed=first, generation=3)[0].returncode == 0
    proc, result = client('rollback', bundle=shared, managed=first, generation=4)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'shared bytes'
    assert not (client.home / 'tool2').exists()


def inventory_backup(client):
    state = client.tmp / 'apply'
    record = json.loads((state / 'journal.jsonl').read_text().splitlines()[-1])
    operation = next(item for item in record['ops'] if item['path'] == str(state / 'inventory.json'))
    return state / operation['before']['backup']


def test_rollback_revalidates_restored_exclusive_roots_and_every_delete(client):
    first = archive([('payload', 'file', b'version 1')])
    root = client.home / '.local/share/kstack/alpha'
    desired = managed(client, [('payload', '.local/share/kstack/alpha/keep')], exclusive=['.local/share/kstack/alpha'])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    second = archive([('payload', 'file', b'version 2')])
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    victim = client.home / 'documents' / 'precious'
    victim.parent.mkdir()
    victim.write_bytes(b'precious')
    saved = inventory_backup(client)
    value = json.loads(saved.read_text())
    value['exclusive'] = [str(client.home / 'documents')]
    saved.write_text(json.dumps(value))
    proc, result = client('rollback', bundle=first, managed=desired, generation=3)
    assert proc.returncode != 0, result
    assert victim.read_bytes() == b'precious'
    assert (root / 'keep').read_bytes() == b'version 2'


def test_rollback_keeps_untouched_files_that_existed_before_the_apply(client):
    root = client.home / '.local/share/kstack/alpha'
    first = archive([('payload', 'file', b'version 1')])
    exclusive = managed(client, [('payload', '.local/share/kstack/alpha/keep')], exclusive=['.local/share/kstack/alpha'])
    assert client(bundle=first, managed=exclusive, generation=1)[0].returncode == 0
    # The next policy stops owning the root, so a file placed there is never pruned by the apply.
    plain = managed(client, [('payload', '.local/share/kstack/alpha/keep')])
    (root / 'preexisting').write_bytes(b'mine')
    second = archive([('payload', 'file', b'version 2')])
    assert client(bundle=second, managed=plain, generation=2)[0].returncode == 0
    (root / 'created-after').write_bytes(b'later')
    proc, result = client('rollback', bundle=first, managed=exclusive, generation=3)
    assert proc.returncode == 0, result
    assert (root / 'preexisting').read_bytes() == b'mine'
    assert not (root / 'created-after').exists()


def test_status_after_a_same_digest_recover_reports_the_restored_generation_and_identity(client):
    shared = archive([('payload', 'file', b'shared bytes')])
    first = managed(client, [('payload', 'tool')])
    second = managed(client, [('payload', 'tool2')])
    assert client(bundle=shared, managed=first, generation=1)[0].returncode == 0
    before = status(client)[1]
    assert client(bundle=shared, managed=second, generation=2)[0].returncode == 0
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert result['committed_generation'] == 1
    after = status(client)[1]
    # Generation 2 was reverted: reporting it next to the unchanged digest would fake an in-sync host.
    assert after['committed_generation'] == 1
    assert after['digest'] == before['digest']
    assert after['committed_identity'] == before['committed_identity']
    assert (client.home / 'tool').read_bytes() == b'shared bytes'
    assert not (client.home / 'tool2').exists()


# --- GAP1: every read goes through no-follow directory descriptors -------------------------------

def swapped(tmp_path, *names):
    """Build tmp/real/<names...>, then replace tmp/real with a symlink to a decoy tree holding the same names."""
    decoy = tmp_path / 'decoy'
    target = decoy.joinpath(*names)
    target.parent.mkdir(parents=True)
    return decoy, target


def test_exclusive_scan_refuses_a_swapped_ancestor(tmp_path):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    decoy, target = swapped(tmp_path, 'root')
    (target / 'sub').mkdir(parents=True)
    (target / 'sub' / 'outside').write_bytes(b'x')
    (tmp_path / 'a').symlink_to(decoy)
    with pytest.raises(ProtocolError):
        core.exclusive_extras(tmp_path / 'a' / 'root', set())


def test_exclusive_membership_refuses_a_swapped_ancestor(tmp_path):
    from kstack_apply import core
    decoy, target = swapped(tmp_path, 'root')
    target.mkdir()
    (target / 'outside').write_bytes(b'x')
    (tmp_path / 'a').symlink_to(decoy)
    assert core.exclusive_membership({'exclusive': [str(tmp_path / 'a' / 'root')]}) == {str(tmp_path / 'a' / 'root'): None}


def test_drift_does_not_trust_a_file_behind_a_swapped_ancestor(client):
    from kstack_apply import core, storage
    import shutil
    bundle = archive([('payload', 'file', b'hub bytes')])
    assert client(bundle=bundle, managed=managed(client, [('payload', 'dir/tool')]))[0].returncode == 0
    cfg = core.Config(dict(client.env))
    old, active = core.inventory(cfg), storage.read_pointer(cfg.state / 'current')
    assert core.drift(cfg, old, active) == ([], False)
    decoy = client.tmp / 'decoy'
    shutil.copytree(client.home / 'dir', decoy)
    shutil.rmtree(client.home / 'dir')
    (client.home / 'dir').symlink_to(decoy)
    found, _ = core.drift(cfg, old, active)
    assert str(client.home / 'dir' / 'tool') in found


def test_tree_signature_refuses_a_swapped_root(tmp_path):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    decoy, target = swapped(tmp_path, 'release')
    target.mkdir()
    (target / 'f').write_bytes(b'x')
    (tmp_path / 'a').symlink_to(decoy)
    with pytest.raises(ProtocolError):
        core.tree_signature(tmp_path / 'a' / 'release')


def test_plan_reads_refuse_a_swapped_settings_ancestor(client, monkeypatch):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    cfg = core.Config(dict(client.env))
    harness = next(iter(core.SUPPORTED))
    settings = cfg.paths[harness]
    decoy = client.tmp / 'decoy'
    decoy.mkdir()
    (decoy / settings.name).write_text('{"hooks": {}}')
    real = settings.parent
    if real.exists():
        real.rename(client.tmp / 'moved')
    real.symlink_to(decoy)
    monkeypatch.setattr(core, 'no_symlink_ancestors', lambda path: None)
    bundle = archive([('payload', 'file', b'x')])
    members = core.validate_tar(bundle)
    with pytest.raises(ProtocolError):
        core.build_plan(managed(client, []), cfg, members, bundle, {'files': [], 'symlinks': [], 'entries': {}})


def test_plan_target_read_refuses_a_swapped_ancestor(client, monkeypatch):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    cfg = core.Config(dict(client.env))
    decoy = client.tmp / 'decoy'
    decoy.mkdir()
    (decoy / 'tool').write_bytes(b'hub bytes')
    (client.home / 'dir').symlink_to(decoy)
    monkeypatch.setattr(core, 'no_symlink_ancestors', lambda path: None)
    bundle = archive([('payload', 'file', b'hub bytes')])
    members = core.validate_tar(bundle)
    with pytest.raises(ProtocolError):
        core.build_plan(managed(client, [('payload', 'dir/tool')]), cfg, members, bundle,
                        {'files': [], 'symlinks': [], 'entries': {}})


def test_backup_read_during_restore_refuses_a_swapped_ancestor(client):
    from kstack_apply import core
    from kstack_apply.protocol import ProtocolError
    cfg = core.Config(dict(client.env))
    cfg.state.mkdir(parents=True, exist_ok=True)
    decoy = client.tmp / 'decoy'
    decoy.mkdir()
    (decoy / 'file').write_bytes(b'attacker bytes')
    (cfg.state / 'backups').symlink_to(decoy)
    before = {'kind': 'file', 'backup': 'backups/file', 'mode': 0o600}
    with pytest.raises(ProtocolError):
        core.restore_operation(cfg, client.home / 'tool', before)


def test_storage_restore_and_fingerprint_refuse_a_swapped_backup_ancestor(client):
    from kstack_apply import storage
    from kstack_apply.protocol import ProtocolError
    state = client.tmp / 'state'
    state.mkdir()
    decoy = client.tmp / 'decoy'
    decoy.mkdir()
    (decoy / 'file').write_bytes(b'attacker bytes')
    (state / 'backups').symlink_to(decoy)
    before = {'kind': 'file', 'backup': 'backups/file', 'mode': 0o600}
    with pytest.raises(ProtocolError):
        storage.before_fingerprint(before, state)
    with pytest.raises(ProtocolError):
        storage.restore(client.home / 'tool', before, state)
    assert not (client.home / 'tool').exists()


@pytest.mark.parametrize('name', ['read_json', 'generation', 'journal_records', 'last_record', 'read_pointer'])
def test_state_reads_refuse_a_swapped_state_ancestor(tmp_path, name):
    from kstack_apply import storage
    from kstack_apply.protocol import ProtocolError
    decoy = tmp_path / 'decoy'
    (decoy / 'state').mkdir(parents=True)
    (decoy / 'state' / 'generation').write_text('7')
    (decoy / 'state' / 'journal.jsonl').write_text(json.dumps({'id': 'x', 'ops': []}) + '\n')
    (decoy / 'state' / 'f.json').write_text('{"a": 1}')
    (decoy / 'state' / 'current').symlink_to('releases/sha256-' + 'a' * 64)
    (tmp_path / 'a').symlink_to(decoy)
    state = tmp_path / 'a' / 'state'
    call = {'read_json': lambda: storage.read_json(state / 'f.json'), 'generation': lambda: storage.generation(state),
            'journal_records': lambda: storage.journal_records(state), 'last_record': lambda: storage.last_record(state),
            'read_pointer': lambda: storage.read_pointer(state / 'current', windows=False)}[name]
    with pytest.raises(ProtocolError):
        call()
