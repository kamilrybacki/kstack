"""Black-box protocol tests; all paths and signing keys are disposable fixtures."""
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile

import pytest

import posix_marks

ROOT = Path(__file__).resolve().parents[2]

@pytest.fixture
def client(tmp_path):
    if not shutil.which('ssh-keygen'):
        pytest.skip('ssh-keygen is required for signature integration tests')
    home = tmp_path / 'home'
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith('KSTACK_') and not k.startswith('SSH_')}
    # USERPROFILE is what Path.home() reads on Windows; HOME alone would point the child at the real profile.
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(tmp_path / 'appdata'), XDG_CONFIG_HOME=str(tmp_path / 'config'), XDG_STATE_HOME=str(tmp_path / 'state'))
    key = tmp_path / 'key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True, env=env)
    allowed = tmp_path / 'allowed'
    allowed.write_text('kstack-hub ' + key.with_suffix('.pub').read_text())
    config = Path(env['XDG_CONFIG_HOME']) / 'kstack' / 'env'
    config.parent.mkdir(parents=True)
    config.write_text(f'KSTACK_HOST_ID=main-host\nKSTACK_APPLY_ALLOWED_SIGNERS={allowed}\nKSTACK_APPLY_STATE_DIR={tmp_path / "apply"}\n')
    def run(op='apply', generation=1, bundle=b'', managed=None, host='main-host', namespace='kstack-bundle', mutate=None, raw=None, extra_env=None, overrides=None, unsigned=False, timeout=None):
        header = {'v': 1, 'op': op, 'host': host, 'digest': 'sha256:' + hashlib.sha256(bundle).hexdigest(), 'generation': generation, 'issued_at': '2026-01-01T00:00:00Z', 'managed': managed or {'files': [], 'entries': {}, 'symlinks': []}}
        header.update(overrides or {})
        signed_sig = (tmp_path / 'signed').with_suffix('.sig')
        signed_sig.unlink(missing_ok=True)
        data = json.dumps(header, sort_keys=True, separators=(',', ':')).encode()
        signed = tmp_path / 'signed'
        signed.write_bytes(data)
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(key), '-n', namespace, str(signed)], check=True, env=env)
        signature = signed.with_suffix('.sig').read_bytes()
        if unsigned:
            signature = b''
        if mutate:
            data = mutate(data)
        envelope = struct.pack('>I', len(data)) + data + struct.pack('>I', len(signature)) + signature + bundle
        child_env = dict(env, PYTHONPATH=str(ROOT / 'scripts'))
        child_env.update(extra_env or {})
        proc = subprocess.run([sys.executable, '-m', 'kstack_apply'], input=envelope if raw is None else raw, capture_output=True, env=child_env, timeout=timeout)
        return proc, json.loads(proc.stdout)
    run.home, run.env, run.tmp = home, env, tmp_path
    return run


def archive(items):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w') as tar:
        for name, kind, value in items:
            info = tarfile.TarInfo(name)
            if kind == 'file':
                info.size = len(value)
                tar.addfile(info, io.BytesIO(value))
            else:
                info.type = kind
                info.linkname = value
                tar.addfile(info)
    return out.getvalue()


def test_signed_status_and_host_mismatch(client):
    proc, result = client('status')
    assert proc.returncode == 0 and result['ok'] and result['host'] == 'main-host'
    proc, result = client('status', host='other-host')
    assert proc.returncode != 0 and not result['ok']

@pytest.mark.parametrize('raw', [b'\x00', struct.pack('>I', 100000000)])
def test_rejects_bad_envelope(client, raw):
    proc, result = client(raw=raw)
    assert proc.returncode != 0 and not result['ok']

@pytest.mark.parametrize('kwargs', [{'namespace': 'wrong'}, {'mutate': lambda b: b.replace(b'main-host', b'bad--host')}])
def test_rejects_wrong_signature(client, kwargs):
    proc, result = client('status', **kwargs)
    assert proc.returncode != 0 and not result['ok']

@pytest.mark.parametrize('items', [
    [('../escape', 'file', b'x')], [('/absolute', 'file', b'x')], [('C:/drive', 'file', b'x')],
    [('a', tarfile.SYMTYPE, '../../escape')], [('a', tarfile.LNKTYPE, '../escape')],
    [('a', tarfile.FIFOTYPE, '')], [('a', 'file', b'1'), ('a', 'file', b'2')],
])
def test_rejects_unsafe_tar(client, items):
    proc, result = client(bundle=archive(items))
    assert proc.returncode != 0 and result['error']['code'] == 'unsafe_tar'
    assert not (client.tmp / 'apply' / 'current').exists()


def test_recover_refused_over_ssh(client):
    proc, result = client('recover', extra_env={'SSH_CONNECTION': 'fixture'})
    assert proc.returncode != 0 and not result['ok']


def test_adopts_unmarked_legacy_command_from_literal_home_state(client):
    settings = client.home / '.claude' / 'settings.json'
    settings.parent.mkdir()
    settings.write_text('{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"old-hook"}]}]}}')
    legacy = client.home / '.local/state/dotfiles-hooks-registry/managed.json'
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({'claude': ['old-hook']}))
    proc, result = client(bundle=archive([]))
    assert proc.returncode == 0, result
    assert 'old-hook' not in settings.read_text()


def test_apply_rejects_replayed_generation(client):
    empty = archive([])
    proc, result = client(bundle=empty, generation=2)
    assert proc.returncode == 0, result
    for generation in (1, 2):
        proc, result = client(bundle=empty, generation=generation)
        assert proc.returncode != 0 and not result['ok']


def test_overwrites_unmanaged_file_and_keeps_a_backup(client):
    target = client.home / 'custom'
    target.write_text('user data')
    desired = {'files': [{'source': 'payload', 'target': str(target)}], 'entries': {}, 'symlinks': []}
    proc, result = client(bundle=archive([('payload', 'file', b'bundle')]), managed=desired)
    assert proc.returncode == 0, result
    assert target.read_bytes() == b'bundle'
    backups = [path.read_bytes() for path in (client.tmp / 'apply' / 'backups').rglob('*') if path.is_file()]
    assert b'user data' in backups


def test_adopts_identical_unmanaged_file_then_prunes_it(client):
    target = client.home / 'custom'
    target.write_bytes(b'bundle')
    target.chmod(0o600)
    desired = {'files': [{'source': 'payload', 'target': str(target)}], 'entries': {}, 'symlinks': []}
    proc, result = client(bundle=archive([('payload', 'file', b'bundle')]), managed=desired, generation=1)
    assert proc.returncode == 0, result
    assert target.read_bytes() == b'bundle'
    if os.name != 'nt':  # Windows has no permission bits to prove the adoption left the file alone
        assert target.stat().st_mode & 0o777 == 0o600  # adopted without a write
    proc, result = client(bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert not target.exists()


@posix_marks.SYMLINKS
def test_does_not_adopt_identical_content_behind_symlink(client):
    real = client.home / 'real'
    real.write_bytes(b'bundle')
    target = client.home / 'custom'
    target.symlink_to(real)
    desired = {'files': [{'source': 'payload', 'target': str(target)}], 'entries': {}, 'symlinks': []}
    proc, result = client(bundle=archive([('payload', 'file', b'bundle')]), managed=desired)
    assert proc.returncode != 0 and not result['ok']
    assert target.is_symlink() and real.read_bytes() == b'bundle'


def test_legacy_inventory_does_not_authorize_unrelated_file_deletion(client):
    target = client.home / 'custom'
    target.write_text('user data')
    legacy = client.home / '.local/state/dotfiles-hooks-registry/managed.json'
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({'claude': [str(target)]}))
    proc, result = client(bundle=archive([]))
    assert proc.returncode == 0, result
    assert target.read_text() == 'user data'


def test_unmanaged_hook_bytes_survive_pruning(client):
    settings = client.home / '.claude/settings.json'
    settings.parent.mkdir()
    untouched = '{  "type" : "command", "command" : "user hook"  }'
    settings.write_text('{"hooks":{"Stop":[{"hooks":[' + untouched + ',{"type":"command","command":"old-hook","_managedBy":"dotfiles-hooks-registry"}]}]}}')
    proc, result = client(bundle=archive([]))
    assert proc.returncode == 0, result
    assert untouched in settings.read_text()
    assert 'old-hook' not in settings.read_text()


def managed_file(client, content=b'first', name='payload', target='tool'):
    return archive([(name, 'file', content)]), {
        'files': [{'source': name, 'target': str(client.home / target)}],
        'entries': {}, 'symlinks': []}


def entry(identity='hook-one', program='tool', args=None, **options):
    return dict(id=identity, event='stop', program=program, args=args or [],
                timeout_sec=3, fail_open=True, **options)


def test_install_prune_rollback_preserves_preceding_live_user_edits(client):
    settings = client.home / '.claude/settings.json'
    settings.parent.mkdir()
    user = '{ "type" : "command", "command":"custom", "timeout": 9 }'
    settings.write_text('{ "hooks": {"Stop":[{"matcher":"*","hooks":[' + user + ']}]},"user":true }')
    bundle1, desired1 = managed_file(client)
    desired1['entries'] = {'claude': [entry()]}
    proc, result = client(bundle=bundle1, managed=desired1)
    assert proc.returncode == 0, result
    first_digest = result['digest']
    assert (client.home / 'tool').read_bytes() == b'first'
    assert user in settings.read_text()
    # This edit happened after apply 1, but before apply 2: rollback must retain it.
    edited = settings.read_text().replace('"custom"', '"custom edited"')
    settings.write_text(edited)
    proc, result = client(bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert not (client.home / 'tool').exists()
    assert 'custom edited' in settings.read_text() and 'tool' not in settings.read_text()
    journal = [json.loads(line) for line in (client.tmp / 'apply/journal.jsonl').read_text().splitlines()]
    assert journal[-1]['ops'] and any(op['action'] == 'delete' and op['before'] for op in journal[-1]['ops'])
    assert list((client.tmp / 'apply/backups').rglob('*'))
    proc, result = client('rollback', generation=3, bundle=bundle1, managed=desired1)
    assert proc.returncode == 0, result
    assert result['generation'] == 3 and result['digest'] == first_digest
    assert settings.read_text() == edited
    assert (client.home / 'tool').read_bytes() == b'first'
    assert (client.tmp / 'apply/generation').read_text().strip() == '3'
    proc, result = client(bundle=bundle1, managed=desired1, generation=2)
    assert proc.returncode != 0


@pytest.mark.parametrize('legacy_location', ['literal', 'xdg'])
def test_adoption_command_lists_marker_and_codex_timeout(client, legacy_location):
    for harness, location in [('claude', '.claude/settings.json'), ('codex', '.codex/hooks.json')]:
        path = client.home / location
        path.parent.mkdir()
        path.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [
            {'type': 'command', 'command': 'old-hook'},
            {'type': 'command', 'command': 'older-hook', '_managedBy': 'dotfiles-hooks-registry'},
            {'type': 'command', 'command': 'user-hook'},
        ]}]}}))
    root = client.home / '.local/state' if legacy_location == 'literal' else Path(client.env['XDG_STATE_HOME'])
    legacy = root / 'dotfiles-hooks-registry/managed.json'
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({'claude': ['old-hook'], 'codex': ['old-hook']}))
    desired = {'files': [], 'symlinks': [], 'entries': {'claude': [entry()], 'codex': [entry()]}}
    proc, result = client(bundle=archive([]), managed=desired)
    assert proc.returncode == 0, result
    for harness, location, timeout in [('claude', '.claude/settings.json', 3), ('codex', '.codex/hooks.json', 3000)]:
        text = (client.home / location).read_text()
        assert 'old-hook' not in text and 'older-hook' not in text and '_managedBy' not in text
        hooks = json.loads(text)['hooks']['Stop']
        assert len(hooks) == 2 and hooks[-1]['hooks'][0]['timeout'] == timeout
    # Applying the same desired set again doesn't duplicate hooks.
    proc, result = client(bundle=archive([]), managed=desired, generation=2)
    assert proc.returncode == 0, result
    assert len(json.loads((client.home / '.codex/hooks.json').read_text())['hooks']['Stop']) == 2


@posix_marks.SYMLINKS
def test_release_retention_symlink_and_candidates(client):
    candidate = client.home / '.local/bin/old'
    candidate.parent.mkdir(parents=True)
    candidate.symlink_to(client.home / 'Code/cellarette/no-longer-present')
    unknown = client.home / '.local/bin/user'
    unknown.symlink_to(client.home / 'not-a-checkout/missing')
    digests = []
    for generation in range(1, 5):
        bundle, desired = managed_file(client, str(generation).encode())
        desired['symlinks'] = [{'source': 'payload', 'target': str(client.home / 'link')}]
        proc, result = client(bundle=bundle, managed=desired, generation=generation)
        assert proc.returncode == 0, result
        digests.append(result['digest'])
        assert (client.home / 'link').read_bytes() == str(generation).encode()
    state = client.tmp / 'apply'
    assert (state / 'current').is_symlink()
    assert (state / 'current/payload').read_bytes() == b'4'
    releases = set(p.name.replace('sha256-', 'sha256:', 1) for p in (state / 'releases').iterdir())
    # Default retention keeps five transactions, and each one pins the releases it can restore.
    assert set(digests) <= releases
    assert any(c['path'] == str(candidate) and c['reason'] for c in result['candidates'])
    assert not any(c['path'] == str(unknown) for c in result['candidates'])
    assert candidate.is_symlink() and unknown.is_symlink()


@posix_marks.TAR_LINKS
def test_internal_tar_links_extract_safely(client):
    bundle = archive([('dir/value', 'file', b'valid'), ('soft', tarfile.SYMTYPE, 'dir/value'), ('hard', tarfile.LNKTYPE, 'dir/value')])
    proc, result = client(bundle=bundle)
    assert proc.returncode == 0, result
    current = client.tmp / 'apply/current'
    assert (current / 'soft').read_bytes() == b'valid'
    assert (current / 'hard').read_bytes() == b'valid'


@pytest.mark.parametrize('items', [
    [('a', tarfile.SYMTYPE, 'b'), ('b', tarfile.SYMTYPE, '../out'), ('a/x', 'file', b'x')],
    [('a', 'file', b'x'), ('a/b', 'file', b'y')],
    [('link', tarfile.LNKTYPE, 'missing')],
    [('loop', tarfile.SYMTYPE, 'loop')],
    [('dev', tarfile.CHRTYPE, '')],
])
def test_rejects_tar_topology_before_writes(client, items):
    proc, result = client(bundle=archive(items))
    assert proc.returncode != 0 and result['error']['code'] == 'unsafe_tar'
    assert not (client.tmp / 'apply').exists()


@pytest.mark.parametrize('overrides', [
    {'v': True}, {'generation': True}, {'generation': -1}, {'issued_at': 'yesterday'},
    {'managed': {'files': 'wrong', 'entries': {}, 'symlinks': []}},
    {'managed': {'files': [], 'entries': {'unknown-harness': [entry()]}, 'symlinks': []}},
])
def test_validates_header_and_managed_schema_before_writes(client, overrides):
    proc, result = client(bundle=archive([]), overrides=overrides)
    assert proc.returncode != 0 and not result['ok']
    assert not (client.tmp / 'apply').exists()


def test_invalid_last_target_does_not_write_first_target(client):
    bundle, desired = managed_file(client)
    desired['files'].append({'source': 'missing', 'target': str(client.home / 'other')})
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode != 0
    assert not (client.home / 'tool').exists()
    assert not (client.tmp / 'apply').exists()


def test_unsigned_local_recover_and_monotonic_generation(client):
    bundle, desired = managed_file(client)
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    # A user edit to an already managed file precedes apply 2.
    (client.home / 'tool').write_bytes(b'local edit')
    bundle2, desired2 = managed_file(client, b'second')
    assert client(bundle=bundle2, managed=desired2, generation=2)[0].returncode == 0
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert (client.home / 'tool').read_bytes() == b'local edit'
    assert result['generation'] == 2
    from kstack_apply import storage
    current = storage.read_pointer(client.tmp / 'apply' / 'current')
    assert (client.tmp / 'apply' / 'releases' / storage.release_name(current) / 'payload').read_bytes() == b'first'
    # Recover is idempotent and doesn't undo another historical apply.
    assert client('recover', unsigned=True)[0].returncode == 0
    assert (client.home / 'tool').read_bytes() == b'local edit'
    assert client(bundle=bundle, managed=desired, generation=2)[0].returncode != 0


def test_rollback_requires_kept_release(client):
    assert client(bundle=archive([]))[0].returncode == 0
    proc, result = client('rollback', generation=2, bundle=archive([('unseen', 'file', b'x')]))
    assert proc.returncode != 0
    assert (client.tmp / 'apply/generation').read_text().strip() == '1'


def test_wrong_key_and_digest_rejected_without_state(client):
    allowed = client.tmp / 'allowed'
    allowed.write_text('other-principal ' + (client.tmp / 'key.pub').read_text())
    assert client('status')[0].returncode != 0
    allowed.write_text('kstack-hub ' + (client.tmp / 'key.pub').read_text())
    proc, result = client(bundle=archive([]), overrides={'digest': 'sha256:' + '0' * 64})
    assert proc.returncode != 0
    assert not (client.tmp / 'apply').exists()


def test_status_subscription_preflight_and_no_state_write(client):
    cfg = Path(client.env['XDG_CONFIG_HOME']) / 'kstack/env'
    with cfg.open('a') as out:
        out.write('KSTACK_SUBSCRIPTION=fixture-subscription\n')
    proc, result = client('status')
    assert proc.returncode == 0, result
    assert result['subscription'] == 'fixture-subscription'
    assert set(result['preflight']['paths']) >= {'claude', 'codex', 'agy', 'pi', 'opencode'}
    assert result['generation'] == 0 and result['digest'] is None
    assert not (client.tmp / 'apply').exists()


@posix_marks.SYMLINKS
def test_target_under_symlinked_parent_is_rejected(client):
    outside = client.tmp / 'outside'
    outside.mkdir()
    (client.home / 'parent').symlink_to(outside, target_is_directory=True)
    bundle, desired = managed_file(client, target='parent/tool')
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode != 0 and not (outside / 'tool').exists()


def test_settings_validation_precedes_file_writes(client):
    cfg = client.home / '.codex/hooks.json'
    cfg.parent.mkdir()
    cfg.write_text('not json')
    bundle, desired = managed_file(client)
    proc, result = client(bundle=bundle, managed=desired)
    assert proc.returncode != 0 and not (client.home / 'tool').exists()


def visible_commands(text):
    """Decode PowerShell -EncodedCommand payloads (Windows hook form) so asserts see the program."""
    import base64
    return re.sub(r'-EncodedCommand ([A-Za-z0-9+/=]+)',
                  lambda m: base64.b64decode(m.group(1)).decode('utf-16le'), text)


def test_rollback_remerges_live_user_hook_edits_after_last_apply(client):
    settings = client.home / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text('{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"user before"}]}]}}')
    bundle, desired = managed_file(client)
    desired['entries'] = {'claude': [entry()]}
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    assert client(bundle=archive([]), generation=2)[0].returncode == 0
    settings.write_text(settings.read_text().replace('user before', 'user after'))
    proc, result = client('rollback', generation=3, bundle=bundle, managed=desired)
    assert proc.returncode == 0, result
    assert 'user after' in settings.read_text()
    assert 'tool' in visible_commands(settings.read_text())


def test_recover_snapshots_later_user_edits_before_restoring(client):
    bundle, desired = managed_file(client)
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    (client.home / 'tool').write_bytes(b'user after')
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert not (client.home / 'tool').exists()
    assert any(path.read_bytes() == b'user after' for path in (client.tmp / 'apply/backups').rglob('*') if path.is_file())


def test_unmanaged_crlf_bytes_are_unchanged(client):
    settings = client.home / '.claude/settings.json'
    settings.parent.mkdir()
    hook = b'{\r\n  "type": "command",\r\n  "command": "user"\r\n}'
    settings.write_bytes(b'{"hooks":{"Stop":[{"hooks":[' + hook + b', {"command":"old", "_managedBy":"dotfiles-hooks-registry"}]}]}}')
    proc, result = client(bundle=archive([]))
    assert proc.returncode == 0, result
    assert hook in settings.read_bytes()


@pytest.mark.parametrize('name', ['dir/file:stream', 'dir/C:payload'])
def test_tar_rejects_windows_drive_and_stream_components(client, name):
    proc, result = client(bundle=archive([(name, 'file', b'x')]))
    assert proc.returncode != 0 and result['error']['code'] == 'unsafe_tar'
    assert not (client.tmp / 'apply').exists()


@posix_marks.SYMLINKS
def test_recover_rejects_changed_parent_of_pruned_target(client):
    bundle, desired = managed_file(client, target='dir/tool')
    assert client(bundle=bundle, managed=desired)[0].returncode == 0
    assert client(bundle=archive([]), generation=2)[0].returncode == 0
    (client.home / 'dir').rmdir()
    outside = client.tmp / 'outside'
    outside.mkdir()
    (client.home / 'dir').symlink_to(outside, target_is_directory=True)
    proc, result = client('recover', unsigned=True)
    assert proc.returncode != 0 and not result['ok']
    assert not (outside / 'tool').exists()
    assert (client.tmp / 'apply/generation').read_text() == '2'


def test_wrong_signing_key(client):
    key = client.tmp / 'independent-key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True, env=client.env)
    (client.tmp / 'allowed').write_text('kstack-hub ' + key.with_suffix('.pub').read_text())
    proc, result = client('status')
    assert proc.returncode != 0 and not result['ok']
    assert not (client.tmp / 'apply').exists()


@posix_marks.FLOCK
def test_lock_contention_json_output(client):
    import fcntl
    state = client.tmp / 'apply'
    state.mkdir()
    with (state / 'apply.lock').open('wb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        proc, result = client(bundle=archive([]))
    assert proc.returncode != 0 and result['error']['code'] == 'locked'
    assert not (state / 'current').exists()


def test_rollback_restores_hook_even_if_last_apply_did_not_change_settings(client):
    settings = client.home / '.claude/settings.json'
    first, desired = managed_file(client, b'first')
    second, _ = managed_file(client, b'second')
    desired['entries'] = {'claude': [entry(program='managed-tool')]}
    assert client(bundle=first, managed=desired)[0].returncode == 0
    _, applied = client(bundle=second, managed=desired, generation=2)
    assert applied['ok'] and applied['applied']['merged'] == []
    user_hook = '{ "type" : "command", "command" : "user-tool" }'
    settings.write_text('{"hooks":{"Stop":[{"hooks":[' + user_hook + ']}]},"user_edit":true}')

    proc, result = client('rollback', generation=3, bundle=first, managed=desired)

    assert proc.returncode == 0, result
    text = settings.read_text()
    assert 'managed-tool' in visible_commands(text)
    assert user_hook in text
    assert json.loads(text)['user_edit'] is True


@pytest.mark.parametrize('operation', ['status', 'recover'])
def test_optional_archive_must_also_be_safe(client, operation):
    bundle = archive([('/absolute', 'file', b'fixture')])

    proc, result = client(operation, bundle=bundle, unsigned=operation == 'recover')

    assert proc.returncode != 0
    assert result['error']['code'] == 'unsafe_tar'
    assert not (client.tmp / 'apply').exists()


# --- exclusive prune removes empty directories ------------------------------------------------------

EXCLUSIVE = '.local/share/kstack/alpha'


def exclusive_managed(client, files):
    return {'files': [{'source': source, 'target': str(client.home / target)} for source, target in files],
            'entries': {}, 'symlinks': [], 'exclusive': [str(client.home / EXCLUSIVE)]}


def keep_bundle():
    return archive([('payload', 'file', b'hub bytes')])


def keep_managed(client):
    return exclusive_managed(client, [('payload', EXCLUSIVE + '/keep')])


def test_exclusive_prune_removes_stray_empty_directory(client):
    root = client.home / EXCLUSIVE
    (root / 'stray-empty').mkdir(parents=True)
    proc, result = client(bundle=keep_bundle(), managed=keep_managed(client))
    assert proc.returncode == 0, result
    assert not (root / 'stray-empty').exists()
    assert str(root / 'stray-empty') in result['applied']['pruned']


def test_exclusive_prune_removes_directory_emptied_by_file_prune(client):
    root = client.home / EXCLUSIVE
    (root / 'old').mkdir(parents=True)
    (root / 'old' / 'stale').write_bytes(b'stale bytes')
    proc, result = client(bundle=keep_bundle(), managed=keep_managed(client))
    assert proc.returncode == 0, result
    assert not (root / 'old').exists()
    assert (root / 'keep').read_bytes() == b'hub bytes'


def test_exclusive_prune_removes_nested_empty_directories_but_keeps_root(client):
    root = client.home / EXCLUSIVE
    (root / 'a' / 'b' / 'c').mkdir(parents=True)
    (root / 'a' / 'b' / 'c' / 'leaf').write_bytes(b'leaf')
    (root / 'a' / 'sibling').mkdir()
    desired = exclusive_managed(client, [])
    proc, result = client(bundle=keep_bundle(), managed=desired)
    assert proc.returncode == 0, result
    assert root.is_dir() and not root.is_symlink()
    assert list(root.iterdir()) == []
    pruned = result['applied']['pruned']
    assert str(root) not in pruned
    # Deepest first: a child is removed before its parent.
    assert pruned.index(str(root / 'a' / 'b' / 'c')) < pruned.index(str(root / 'a' / 'b')) < pruned.index(str(root / 'a'))


def test_exclusive_prune_keeps_directory_holding_a_managed_file(client):
    root = client.home / EXCLUSIVE
    (root / 'sub').mkdir(parents=True)
    (root / 'sub' / 'stale').write_bytes(b'stale')
    desired = exclusive_managed(client, [('payload', EXCLUSIVE + '/sub/keep')])
    proc, result = client(bundle=keep_bundle(), managed=desired)
    assert proc.returncode == 0, result
    assert (root / 'sub' / 'keep').read_bytes() == b'hub bytes'
    assert not (root / 'sub' / 'stale').exists()
    assert str(root / 'sub') not in result['applied']['pruned']
    # A second apply with nothing to prune keeps the managed file and its directory.
    proc, result = client(bundle=keep_bundle(), managed=desired, generation=2)
    assert proc.returncode == 0, result
    assert (root / 'sub' / 'keep').read_bytes() == b'hub bytes'


@posix_marks.SYMLINKS
def test_exclusive_prune_does_not_follow_symlink_to_outside_directory(client):
    root = client.home / EXCLUSIVE
    (root / 'nested').mkdir(parents=True)
    outside = client.home / 'outside'
    (outside / 'empty-inside').mkdir(parents=True)
    (outside / 'precious').write_bytes(b'precious')
    (root / 'nested' / 'link').symlink_to(outside)
    proc, result = client(bundle=keep_bundle(), managed=keep_managed(client))
    # A symlinked directory inside an exclusive root is refused, never traversed or emptied.
    assert proc.returncode != 0 and not result['ok']
    assert (outside / 'empty-inside').is_dir()
    assert (outside / 'precious').read_bytes() == b'precious'
    assert (root / 'nested' / 'link').is_symlink()
    assert (root / 'nested').is_dir()


def test_recover_recreates_pruned_directories_and_files(client):
    root = client.home / EXCLUSIVE
    (root / 'empty' / 'deeper').mkdir(parents=True)
    (root / 'full').mkdir()
    (root / 'full' / 'stale').write_bytes(b'stale bytes')
    os.chmod(root / 'empty', 0o750)
    proc, result = client(bundle=keep_bundle(), managed=keep_managed(client))
    assert proc.returncode == 0, result
    assert not (root / 'empty').exists() and not (root / 'full').exists()
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert (root / 'empty' / 'deeper').is_dir()
    if os.name != 'nt':  # Windows does not store POSIX permission bits
        assert (root / 'empty').stat().st_mode & 0o777 == 0o750
    assert (root / 'full' / 'stale').read_bytes() == b'stale bytes'
    assert not (root / 'keep').exists()


def test_failed_transaction_rolls_back_pruned_directories(client, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from kstack_apply import core, storage
    root = client.home / EXCLUSIVE
    (root / 'empty' / 'deeper').mkdir(parents=True)
    (root / 'full').mkdir()
    (root / 'full' / 'stale').write_bytes(b'stale bytes')
    bundle = keep_bundle()
    desired = keep_managed(client)
    header = {'v': 1, 'host': 'main-host', 'op': 'apply', 'generation': 1, 'issued_at': '2026-01-01T00:00:00Z',
              'digest': 'sha256:' + hashlib.sha256(bundle).hexdigest(), 'managed': desired}
    real = storage.atomic_write

    def early_failure(path, content, **kwargs):
        if Path(path).name == 'journal.jsonl':
            raise OSError(5, 'forced journal failure')
        return real(path, content, **kwargs)

    monkeypatch.setattr(storage, 'atomic_write', early_failure)
    with pytest.raises(OSError):
        core.execute(header, bundle, core.Config(dict(client.env)), {})
    assert (root / 'empty' / 'deeper').is_dir()
    assert (root / 'full' / 'stale').read_bytes() == b'stale bytes'
    assert not (root / 'keep').exists()
