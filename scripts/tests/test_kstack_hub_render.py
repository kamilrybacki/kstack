"""kstack-hub renderer units: profile, hook entries, manifest, tar and header."""
import io
import json
import os
from pathlib import Path
import sys
import tarfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_hub import HubError
from kstack_hub.bundle import build_bundle
from kstack_hub.hooks import render_entries
from kstack_hub.manifest import collect, load_manifest
from kstack_hub.profile import load_profile, validate_profile
from kstack_hub.tarball import build_tar
from kstack_apply import protocol
from kstack_apply.merge import validate_entries
from hub_fixtures import PI_ONLY_MANIFEST

ROOT = Path(__file__).resolve().parents[2]
PROFILE = {'host': 'main-host', 'home': '/home/example', 'harnesses': ['claude', 'codex', 'pi']}


def hook(command, harnesses=('claude', 'codex'), **extra):
    return dict(id='fixture-hook', event='stop', harnesses=list(harnesses), command=command,
                timeout_sec=5, fail_open=True, description='fixture', **extra)


def registry(*hooks):
    return {'version': 1, 'hooks': list(hooks)}


def write(path, content=b'x', mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(mode)
    return path


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    write(root / 'skills/alpha/SKILL.md', b'alpha skill\n')
    write(root / 'skills/alpha/run.sh', b'#!/bin/sh\n', 0o755)
    write(root / 'skills/beta/SKILL.md', b'beta skill\n')
    write(root / 'skills/beta/__pycache__/x.cpython-310.pyc', b'junk')
    write(root / 'skills/beta/helper.pyc', b'junk')
    write(root / 'pi/extensions/router.ts', b'export {}\n')
    write(root / 'pi/extensions/run.ts', b'#!/bin/sh\n', 0o755)
    write(root / 'pi/extensions/nested/skip.ts', b'nested\n')
    write(root / 'pi/extensions/readme.md', b'not ts\n')
    write(root / 'hooks/registry.json', json.dumps(registry(hook('$HOME/.local/bin/tool --provider {harness}'))).encode())
    write(root / 'hub/bundle.json', PI_ONLY_MANIFEST)
    return root


# --- profile -----------------------------------------------------------------

def test_profile_accepts_fixture(tmp_path):
    path = tmp_path / 'profile.json'
    path.write_text(json.dumps(PROFILE))
    assert load_profile(path) == PROFILE


@pytest.mark.parametrize('profile', [
    dict(PROFILE, extra=1),
    {'host': 'main-host', 'home': '/home/example'},
    dict(PROFILE, home='relative/home'),
    dict(PROFILE, home=''),
    dict(PROFILE, host=''),
    dict(PROFILE, host=7),
    dict(PROFILE, host='bad host'),
    dict(PROFILE, harnesses='claude'),
    dict(PROFILE, harnesses=['claude', 'claude']),
    dict(PROFILE, harnesses=['vim']),
    [],
])
def test_profile_rejects_invalid(profile):
    with pytest.raises(HubError):
        validate_profile(profile)


def test_profile_rejects_malformed_json(tmp_path):
    path = tmp_path / 'profile.json'
    path.write_text('{"host": ')
    with pytest.raises(HubError):
        load_profile(path)


# --- hook entries ------------------------------------------------------------

def test_entries_substitute_home_and_harness():
    entries, notes = render_entries(registry(hook('node $HOME/x/cli.js hook --provider {harness} --event "a b"')),
                                    ['claude', 'codex'], '/home/example')
    assert entries['claude'] == [{'id': 'fixture-hook', 'event': 'stop', 'program': 'node',
                                  'args': ['/home/example/x/cli.js', 'hook', '--provider', 'claude', '--event', 'a b'],
                                  'timeout_sec': 5, 'fail_open': True}]
    assert entries['codex'][0]['args'][3] == 'codex'
    assert notes == []
    validate_entries(entries)


def test_entries_keep_home_with_spaces_and_quotes_as_one_argument():
    home = '/home/ex ample/it\'s "q"'
    entries, _ = render_entries(registry(hook('node $HOME/x/cli.js $HOME')), ['claude'], home)
    assert entries['claude'][0]['args'] == [home + '/x/cli.js', home]
    validate_entries(entries)


@pytest.mark.parametrize('command', ['tool $HOMEFOO', 'tool x$HOME', 'tool $HOME_DIR/x'])
def test_entries_reject_home_not_at_token_boundary(command):
    with pytest.raises(HubError):
        render_entries(registry(hook(command)), ['claude'], '/home/example')


def test_entries_filter_by_both_harness_lists():
    hooks = registry(hook('tool a', harnesses=['claude']), dict(hook('tool b', harnesses=['codex', 'pi']), id='other'))
    entries, notes = render_entries(hooks, ['claude', 'pi'], '/home/example')
    assert [e['id'] for e in entries['claude']] == ['fixture-hook']
    assert 'codex' not in entries
    assert entries['pi'] == []
    assert any('pi' in note for note in notes)


def test_entries_unsupported_harnesses_are_empty_with_note():
    entries, notes = render_entries(registry(hook('tool', harnesses=['claude', 'agy', 'pi', 'opencode'])),
                                    ['claude', 'agy', 'pi', 'opencode'], '/home/example')
    assert entries['agy'] == entries['pi'] == entries['opencode'] == []
    assert len(entries['claude']) == 1
    assert len(notes) == 3
    validate_entries(entries)


def test_entries_pass_matcher_through():
    entries, _ = render_entries(registry(hook('tool', matcher='Bash')), ['claude'], '/home/example')
    assert entries['claude'][0]['matcher'] == 'Bash'


@pytest.mark.parametrize('command', [
    'tool $USER', 'tool ${HOME}x', 'tool `id`', 'tool; rm', 'tool | cat', 'tool & x',
    'tool > out', 'tool < in', 'tool && x', 'tool\nother', 'tool "unterminated', '',
])
def test_entries_reject_shell_constructs(command):
    with pytest.raises(HubError):
        render_entries(registry(hook(command)), ['claude'], '/home/example')


@pytest.mark.parametrize('bad', [
    {'version': 2, 'hooks': []}, {'version': 1}, {'version': 1, 'hooks': [{'id': 'x'}]},
    registry(hook('tool'), hook('tool')),
])
def test_entries_reject_invalid_registry(bad):
    with pytest.raises(HubError):
        render_entries(bad, ['claude'], '/home/example')


def test_real_registry_renders():
    entries, _ = render_entries(json.loads((ROOT / 'hooks/registry.json').read_text()),
                                ['claude', 'codex', 'agy', 'pi', 'opencode'], '/home/example', '/opt/example/kstack')
    validate_entries(entries)
    assert entries['claude'] and entries['codex']
    assert all('$' not in arg and '{' not in arg for e in entries['claude'] for arg in e['args'])
    assert any(arg.startswith('/opt/example/kstack/') for e in entries['claude'] for arg in e['args'])


def test_real_registry_hooks_are_omitted_without_kstack_root():
    entries, notes = render_entries(json.loads((ROOT / 'hooks/registry.json').read_text()),
                                    ['claude'], '/home/example')
    assert entries['claude'] == []
    assert notes


# --- manifest ----------------------------------------------------------------

def test_manifest_collects_pi_extensions_and_not_skills(repo):
    files, symlinks = collect(repo, load_manifest(repo / 'hub/bundle.json'))
    assert symlinks == []
    pairs = {(item.source, item.target) for item in files}
    assert pairs == {
        ('pi/extensions/router.ts', '.pi/agent/extensions/router.ts'),
        ('pi/extensions/run.ts', '.pi/agent/extensions/run.ts'),
    }


def test_recursive_root_skips_bytecode(repo):
    manifest = validate_and_return({'version': 1, 'exclude': ['__pycache__', '*.pyc'], 'symlinks': [], 'files': [
        {'root': 'skills', 'pattern': '*', 'recursive': True, 'target': '.local/share/skills'}]})
    files, _ = collect(repo, manifest)
    assert {item.source for item in files} == {
        'skills/alpha/SKILL.md', 'skills/alpha/run.sh', 'skills/beta/SKILL.md'}


def test_member_names_stay_posix_when_os_path_is_windows(repo, monkeypatch):
    # On Windows os.path.normpath turns slashes into backslashes; tar member names must stay posix.
    import ntpath
    import os
    monkeypatch.setattr(os.path, 'normpath', ntpath.normpath)
    manifest = validate_and_return({'version': 1, 'exclude': ['__pycache__', '*.pyc'], 'symlinks': [], 'files': [
        {'root': 'skills', 'pattern': '*', 'recursive': True, 'target': '.local/share/skills'}]})
    files, _ = collect(repo, manifest)
    assert all('\\' not in item.source and '\\' not in item.target for item in files)


def test_hidden_mapping_ships_a_dotfile_the_global_exclude_would_drop(repo):
    write(repo / 'skills/alpha/.pin', b'pin\n')
    plain = {'root': 'skills/alpha', 'pattern': '.pin', 'target': 'x'}
    manifest = validate_and_return({'version': 1, 'exclude': ['.*'], 'symlinks': [], 'files': [plain]})
    assert collect(repo, manifest)[0] == []
    manifest = validate_and_return({'version': 1, 'exclude': ['.*', '__pycache__'], 'symlinks': [],
                                    'files': [dict(plain, hidden=True)]})
    assert [(m.source, m.target) for m in collect(repo, manifest)[0]] == [('skills/alpha/.pin', 'x/.pin')]


def test_hidden_mapping_only_lifts_dot_excludes_and_needs_a_boolean(repo):
    write(repo / 'skills/alpha/__pycache__/junk.pyc', b'x')
    manifest = validate_and_return({'version': 1, 'exclude': ['.*', '__pycache__'], 'symlinks': [], 'files': [
        {'root': 'skills/alpha', 'pattern': '*', 'recursive': True, 'target': 'x', 'hidden': True}]})
    assert 'x/__pycache__/junk.pyc' not in {m.target for m in collect(repo, manifest)[0]}
    with pytest.raises(HubError):
        validate_and_return({'version': 1, 'symlinks': [], 'files': [
            {'root': 'skills', 'pattern': '*', 'target': 'x', 'hidden': 'yes'}]})


def test_manifest_supports_symlink_mappings(repo):
    manifest = {'version': 1, 'files': [], 'symlinks': [
        {'root': 'skills/alpha', 'pattern': '*.md', 'recursive': False, 'target': '.local/share/alpha'}]}
    files, symlinks = collect(repo, validate_and_return(manifest))
    assert files == [] and [(s.source, s.target) for s in symlinks] == [('skills/alpha/SKILL.md', '.local/share/alpha/SKILL.md')]


def test_harness_mapping_is_skipped_unless_subscribed(repo):
    manifest = load_manifest(repo / 'hub/bundle.json')
    files, _ = collect(repo, manifest, ['claude', 'codex'])
    assert files == []
    files, _ = collect(repo, manifest, ['claude', 'pi'])
    assert len(files) == 2
    assert len(collect(repo, manifest)[0]) == 2  # no profile: nothing filtered


def test_shared_mapping_is_always_included(repo):
    manifest = validate_and_return({'version': 1, 'symlinks': [], 'files': [
        {'root': 'skills/alpha', 'pattern': '*.md', 'target': 'share'},
        {'root': 'pi/extensions', 'pattern': '*.ts', 'target': 'pi', 'harness': 'pi'}]})
    files, _ = collect(repo, manifest, ['claude'])
    assert [item.target for item in files] == ['share/SKILL.md']


def test_manifest_rejects_unknown_harness_and_mode(repo):
    for extra in ({'harness': 'vim'}, {'harness': 3}, {'harness': None}, {'mode': 'wipe'}):
        with pytest.raises(HubError):
            validate_and_return({'version': 1, 'symlinks': [], 'files': [
                dict({'root': 'skills', 'pattern': '*', 'target': 'x'}, **extra)]})


def test_digest_and_managed_set_follow_harness_set(repo):
    claude = build_bundle(repo, dict(PROFILE, harnesses=['claude', 'codex']), 1, '2026-01-01T00:00:00Z')
    pi = build_bundle(repo, PROFILE, 1, '2026-01-01T00:00:00Z')
    assert json.loads(claude.raw)['managed']['files'] == []
    assert not any('.pi/' in item['target'] for item in json.loads(claude.raw)['managed']['files'])
    assert claude.summary['digest'] != pi.summary['digest']
    assert claude.summary['fingerprint'] != pi.summary['fingerprint']


def test_exclusive_mapping_travels_in_managed_set(repo):
    write(repo / 'hub/bundle.json', json.dumps({'version': 1, 'symlinks': [], 'files': [
        {'root': 'skills/alpha', 'pattern': '*', 'target': '.local/share/alpha', 'mode': 'exclusive'}]}).encode())
    managed = json.loads(build_bundle(repo, PROFILE, 1, '2026-01-01T00:00:00Z').raw)['managed']
    assert managed['exclusive'] == ['.local/share/alpha']
    assert all(set(item) == {'source', 'target'} for item in managed['files'])


def validate_and_return(manifest):
    from kstack_hub.manifest import validate_manifest
    return validate_manifest(manifest)


@pytest.mark.parametrize('manifest', [
    {'version': 1, 'files': [{'root': '../x', 'pattern': '*', 'recursive': True, 'target': 'x'}], 'symlinks': []},
    {'version': 1, 'files': [{'root': 'skills', 'pattern': '*', 'recursive': True, 'target': '/abs'}], 'symlinks': []},
    {'version': 1, 'files': [{'root': 'skills', 'pattern': '*', 'recursive': True, 'target': 'a/../b'}], 'symlinks': []},
    {'version': 1, 'files': [{'root': 'skills', 'pattern': '*', 'target': 'x', 'bogus': 1}], 'symlinks': []},
    {'version': 2, 'files': [], 'symlinks': []},
    {'version': 1, 'files': [], 'symlinks': [], 'unknown': True},
])
def test_manifest_rejects_invalid(manifest):
    with pytest.raises(HubError):
        validate_and_return(manifest)


def test_manifest_rejects_repo_symlinks(repo):
    (repo / 'pi/extensions/link.ts').symlink_to('router.ts')
    with pytest.raises(HubError):
        collect(repo, load_manifest(repo / 'hub/bundle.json'))


def test_manifest_rejects_duplicate_targets(repo):
    manifest = validate_and_return({'version': 1, 'symlinks': [], 'files': [
        {'root': 'skills/alpha', 'pattern': '*.md', 'recursive': False, 'target': 'x'},
        {'root': 'skills/beta', 'pattern': '*.md', 'recursive': False, 'target': 'x'}]})
    with pytest.raises(HubError):
        collect(repo, manifest)


def test_real_manifest_collects_from_this_repo():
    files, _ = collect(ROOT, load_manifest(ROOT / 'hub/bundle.json'))
    sources = {item.source for item in files}
    assert not any(s.startswith('skills/') for s in sources)
    assert 'pi/extensions/jev-router.ts' in sources
    assert 'claude-home/RTK.md' in sources and 'claude-home/hooks/rtk-rewrite.sh' in sources
    assert any(s.startswith('claude-home/rules/') for s in sources)
    assert 'claude-home/settings.json' not in sources
    assert not any('__pycache__' in s or s.endswith('.pyc') for s in sources)


# --- tar ---------------------------------------------------------------------

@pytest.mark.skipif(os.name == 'nt', reason='NTFS has no exec bit; the hub renders in a Linux container')
def test_tar_is_deterministic_and_normalized(repo):
    files, _ = collect(repo, load_manifest(repo / 'hub/bundle.json'))
    first = build_tar(repo, [item.source for item in files])
    os.utime(repo / 'pi/extensions/router.ts', (12345, 12345))
    second = build_tar(repo, [item.source for item in reversed(files)])
    assert first == second
    members = protocol.validate_tar(first)
    with tarfile.open(fileobj=io.BytesIO(first)) as archive:
        infos = archive.getmembers()
    names = [info.name for info in infos]
    assert names == sorted(names)
    assert 'pi' in names and 'pi/extensions' in names
    for info in infos:
        assert info.mtime == 0 and info.uid == 0 and info.gid == 0 and info.uname == '' and info.gname == ''
        assert info.isfile() or info.isdir()
    modes = {info.name: info.mode for info in infos}
    assert modes['pi/extensions/run.ts'] == 0o755 and modes['pi/extensions/router.ts'] == 0o644
    assert modes['pi'] == 0o755
    assert set(members) >= {'pi/extensions/router.ts', 'pi/extensions/run.ts'}


def test_tar_handles_long_names(tmp_path):
    name = 'skills/' + 'n' * 120 + '/SKILL.md'
    write(tmp_path / name, b'long')
    data = build_tar(tmp_path, [name])
    assert name in protocol.validate_tar(data)
    assert data == build_tar(tmp_path, [name])


def test_tar_enforces_member_limit(repo, monkeypatch):
    import kstack_hub.tarball as tarball
    monkeypatch.setattr(tarball, 'MAX_MEMBERS', 3)
    with pytest.raises(HubError):
        build_tar(repo, ['skills/alpha/SKILL.md', 'skills/beta/SKILL.md'])


def test_tar_enforces_size_limit(repo, monkeypatch):
    import kstack_hub.tarball as tarball
    monkeypatch.setattr(tarball, 'MAX_BUNDLE', 4)
    with pytest.raises(HubError):
        build_tar(repo, ['skills/alpha/SKILL.md'])


# --- header ------------------------------------------------------------------

def test_bundle_header_is_canonical_and_accepted(repo):
    bundle = build_bundle(repo, PROFILE, generation=7, issued_at='2026-01-01T00:00:00Z')
    header = json.loads(bundle.raw)
    assert bundle.raw == protocol.canonical(header)
    assert set(header) == {'v', 'op', 'host', 'digest', 'generation', 'issued_at', 'managed'}
    assert header['op'] == 'apply' and header['generation'] == 7 and header['v'] == 1
    protocol.check_header(header, bundle.tar, 'main-host')
    assert {'source': 'pi/extensions/run.ts', 'target': '.pi/agent/extensions/run.ts'} in header['managed']['files']
    assert header['managed']['entries']['claude'][0]['args'] == ['--provider', 'claude']
    assert header['managed']['entries']['claude'][0]['program'] == '/home/example/.local/bin/tool'
    again = build_bundle(repo, PROFILE, generation=7, issued_at='2026-01-01T00:00:00Z')
    assert again.raw == bundle.raw and again.tar == bundle.tar


def test_status_bundle_is_empty(repo):
    bundle = build_bundle(repo, PROFILE, generation=3, issued_at='2026-01-01T00:00:00Z', op='status')
    header = json.loads(bundle.raw)
    assert bundle.tar == b''
    assert header['managed'] == {'entries': {}, 'files': [], 'symlinks': []}
    protocol.check_header(header, bundle.tar, 'main-host')


@pytest.mark.parametrize('kwargs', [
    {'generation': -1, 'issued_at': '2026-01-01T00:00:00Z'},
    {'generation': True, 'issued_at': '2026-01-01T00:00:00Z'},
    {'generation': 1, 'issued_at': '2026-01-01 00:00:00'},
    {'generation': 1, 'issued_at': '2026-01-01T00:00:00Z', 'op': 'rollback'},
])
def test_bundle_rejects_bad_header_inputs(repo, kwargs):
    with pytest.raises(HubError):
        build_bundle(repo, PROFILE, **kwargs)


def test_harness_only_change_with_the_same_file_set_changes_the_signed_identity(repo):
    write(repo / 'hooks/registry.json', json.dumps(registry(hook('tool', harnesses=['claude']))).encode())
    one = build_bundle(repo, dict(PROFILE, harnesses=['claude', 'codex']), 1, '2026-01-01T00:00:00Z')
    two = build_bundle(repo, dict(PROFILE, harnesses=['claude', 'codex', 'opencode']), 1, '2026-01-01T00:00:00Z')
    assert one.tar == two.tar
    assert one.summary['digest'] == two.summary['digest']
    assert json.loads(one.raw)['managed']['harnesses'] == ['claude', 'codex']
    assert json.loads(two.raw)['managed']['harnesses'] == ['claude', 'codex', 'opencode']
    assert one.raw != two.raw
    assert one.summary['fingerprint'] != two.summary['fingerprint']


CHECKOUT_HOOK = 'node $HOME/Code/kstack/packages/x/cli.js hook --provider {harness}'
PLAIN_HOOK = 'echo ok {harness}'


def test_kstack_root_replaces_the_default_checkout_path():
    reg = registry(hook(CHECKOUT_HOOK))
    entries, _ = render_entries(reg, ['claude'], '/home/example', '/opt/example/kstack')
    assert entries['claude'][0]['args'][0] == '/opt/example/kstack/packages/x/cli.js'


def test_kstack_root_paths_stay_single_arguments():
    reg = registry(hook('node $HOME/Code/kstack/cli.js {harness}'))
    entries, _ = render_entries(reg, ['claude'], '/home/example', '/opt/with space/kstack')
    assert entries['claude'][0]['args'] == ['/opt/with space/kstack/cli.js', 'claude']


def test_hooks_needing_the_checkout_are_omitted_without_kstack_root():
    other = dict(hook(PLAIN_HOOK), id='plain-hook')
    reg = registry(hook(CHECKOUT_HOOK), other)
    entries, notes = render_entries(reg, ['claude'], '/home/example')
    assert [e['id'] for e in entries['claude']] == ['plain-hook']
    assert any('kstack_root' in n and 'fixture-hook' in n for n in notes)


def test_home_still_expands_for_other_hooks_with_kstack_root():
    reg = registry(hook('echo $HOME/x'))
    entries, _ = render_entries(reg, ['claude'], '/home/example', '/opt/example/kstack')
    assert entries['claude'][0]['args'] == ['/home/example/x']


def test_checkout_prefix_must_be_a_whole_path_component():
    reg = registry(hook('echo $HOME/Code/kstack-other/x'))
    entries, _ = render_entries(reg, ['claude'], '/home/example')
    assert entries['claude'][0]['args'] == ['/home/example/Code/kstack-other/x']


def test_profile_accepts_optional_kstack_root():
    p = validate_profile(dict(PROFILE, kstack_root='/opt/example/kstack'))
    assert p['kstack_root'] == '/opt/example/kstack'
    assert 'kstack_root' not in validate_profile(PROFILE)


@pytest.mark.parametrize('value', ['rel/path', '/a/../b', '/a\x00b', 7, ''])
def test_profile_rejects_invalid_kstack_root(value):
    with pytest.raises(HubError):
        validate_profile(dict(PROFILE, kstack_root=value))


def test_bundle_hooks_use_profile_kstack_root(repo):
    write(repo / 'hooks/registry.json', json.dumps(registry(hook(CHECKOUT_HOOK))).encode())
    profile = dict(PROFILE, harnesses=['claude'], kstack_root='/opt/example/kstack')
    managed = json.loads(build_bundle(repo, profile, 1, '2026-01-01T00:00:00Z').raw)['managed']
    assert managed['entries']['claude'][0]['args'][0] == '/opt/example/kstack/packages/x/cli.js'
    bare = dict(PROFILE, harnesses=['claude'])
    managed = json.loads(build_bundle(repo, bare, 1, '2026-01-01T00:00:00Z').raw)['managed']
    assert managed['entries']['claude'] == []
