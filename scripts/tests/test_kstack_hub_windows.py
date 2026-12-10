"""Hub side of Windows hosts: inventory os key, OS-aware hook rendering, POSIX-only file mappings.

Path-semantics checks use PureWindowsPath inside the code under test, so they run on any OS.
"""
import copy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

from kstack_hub import HubError  # noqa: E402
from kstack_hub.bundle import build_bundle  # noqa: E402
from kstack_hub.hooks import render_entries  # noqa: E402
from kstack_hub.inventory import profile_for, validate_inventory  # noqa: E402
from kstack_hub.manifest import collect, exclusive_dirs, load_manifest, validate_manifest  # noqa: E402
from kstack_hub.profile import validate_profile  # noqa: E402
from test_kstack_hub_inventory import KEY, inventory  # noqa: E402

WIN_HOME = 'C:\\Users\\example'
WIN_PROFILE = {'host': 'main-host', 'home': WIN_HOME, 'harnesses': ['claude', 'codex', 'pi'], 'os': 'windows',
               'kstack_root': 'C:\\Users\\example\\Code\\kstack'}
HOOK = {'id': 'fixture-hook', 'event': 'stop', 'harnesses': ['claude'], 'timeout_sec': 5, 'fail_open': True,
        'command': 'node $HOME/tools/cli.js hook --provider {harness}'}
CHECKOUT_HOOK = dict(HOOK, id='checkout-hook', command='node $HOME/Code/kstack/cli.js hook --provider {harness}')


def windows(**entry):
    return inventory(**{'os': 'windows', 'home': WIN_HOME, **entry})


def test_inventory_os_defaults_to_posix():
    entry = validate_inventory(inventory())['main-host']
    assert entry.get('os', 'posix') == 'posix'
    assert profile_for('main-host', entry).get('os', 'posix') == 'posix'


def test_windows_inventory_entry_loads_and_reaches_the_profile():
    entry = validate_inventory(windows())['main-host']
    assert entry['os'] == 'windows' and entry['home'] == WIN_HOME
    profile = profile_for('main-host', entry, ['claude'])
    assert profile['os'] == 'windows' and profile['home'] == WIN_HOME
    assert validate_profile(profile) == profile


@pytest.mark.parametrize('home', [
    '/home/example', 'C:Users\\example', '\\Users\\example', 'Users\\example', '\\\\server\\share\\x',
    '\\\\?\\C:\\Users\\example', 'C:\\Users\\..\\example', 'C:\\Users\\a\x00b', 'C:\\Users\\a\nb', 'C:\\Users\\a:b',
], ids=['posix', 'drive-relative', 'rooted', 'relative', 'unc', 'extended', 'dotdot', 'nul', 'newline', 'ads'])
def test_windows_home_must_be_absolute_and_drive_qualified(home):
    with pytest.raises(HubError):
        validate_inventory(windows(home=home))


@pytest.mark.parametrize('value', ['Windows', 'darwin', '', None, True, ['windows']])
def test_unknown_os_rejected(value):
    with pytest.raises(HubError):
        validate_inventory(inventory(**{'os': value}))


def test_posix_home_not_accepted_for_posix_when_drive_path_given():
    with pytest.raises(HubError):
        validate_inventory(inventory(home='C:\\Users\\example'))


@pytest.mark.parametrize('home', [
    'C:\\Users\\example\\', 'C:\\Users\\example.', 'C:\\Users\\example ', 'C:\\',
    'C:\\Users\\CON', 'C:\\Users\\NUL', 'C:\\Users\\COM1', 'C:\\Users\\LPT9', 'C:\\Users\\con.txt',
    'C:\\Users/example', 'C:\\Users\\\\example',
], ids=['trailing-sep', 'trailing-dot', 'trailing-space', 'drive-root', 'con', 'nul', 'com1', 'lpt9', 'con-ext',
        'forward-slash', 'double-sep'])
def test_windows_home_rejects_trailing_separator_dot_space_and_reserved(home):
    with pytest.raises(HubError):
        validate_inventory(windows(home=home))


@pytest.mark.parametrize('home', ['C:\\Users\\example', 'C:\\Users\\example\\Code', 'D:\\data\\home'])
def test_windows_home_accepts_multi_component_paths(home):
    assert validate_inventory(windows(home=home))['main-host']['home'] == home


def test_profile_rejects_unknown_os_and_bad_windows_home():
    with pytest.raises(HubError):
        validate_profile(dict(WIN_PROFILE, os='plan9'))
    with pytest.raises(HubError):
        validate_profile(dict(WIN_PROFILE, home='/home/example'))


def test_hook_rendering_uses_windows_home_and_separators():
    entries, _ = render_entries({'version': 1, 'hooks': [HOOK]}, ['claude'], WIN_HOME, os_name='windows')
    entry = entries['claude'][0]
    assert entry['program'] == 'node'
    assert entry['args'][0] == 'C:\\Users\\example\\tools\\cli.js'
    assert '/' not in entry['args'][0]


def test_hook_rendering_keeps_spaces_and_unicode_in_windows_home():
    home = 'C:\\Users\\Zażółć Gęślą'
    entries, _ = render_entries({'version': 1, 'hooks': [HOOK]}, ['claude'], home, os_name='windows')
    assert entries['claude'][0]['args'][0] == home + '\\tools\\cli.js'


def test_hook_rendering_posix_unchanged():
    entries, _ = render_entries({'version': 1, 'hooks': [HOOK]}, ['claude'], '/home/example')
    assert entries['claude'][0]['args'][0] == '/home/example/tools/cli.js'


def test_checkout_hook_uses_windows_kstack_root_and_separators():
    root = 'C:\\Users\\example\\src\\kstack'
    entries, notes = render_entries({'version': 1, 'hooks': [CHECKOUT_HOOK]}, ['claude'], WIN_HOME, root,
                                    os_name='windows')
    assert entries['claude'][0]['args'][0] == 'C:\\Users\\example\\src\\kstack\\cli.js' and notes == []


def test_checkout_hook_left_out_on_windows_without_kstack_root():
    entries, notes = render_entries({'version': 1, 'hooks': [CHECKOUT_HOOK]}, ['claude'], WIN_HOME,
                                    os_name='windows')
    assert entries['claude'] == [] and any('kstack_root' in n for n in notes)


def test_windows_profile_and_inventory_check_kstack_root_with_windows_semantics():
    assert validate_profile(dict(WIN_PROFILE, kstack_root='C:\\Users\\example\\src\\kstack'))['kstack_root'] == 'C:\\Users\\example\\src\\kstack'
    with pytest.raises(HubError):
        validate_profile(dict(WIN_PROFILE, kstack_root='/home/example/Code/kstack'))
    entry = validate_inventory(windows(kstack_root='C:\\Users\\example\\src\\kstack'))['main-host']
    assert profile_for('main-host', entry, ['claude'])['kstack_root'] == 'C:\\Users\\example\\src\\kstack'
    with pytest.raises(HubError):
        validate_inventory(windows(kstack_root='C:\\Users\\..\\x'))


def test_hook_rendering_rejects_unknown_os():
    with pytest.raises(HubError):
        render_entries({'version': 1, 'hooks': [HOOK]}, ['claude'], '/home/example', os_name='beos')


def manifest(**mapping):
    item = {'root': 'claude-home/hooks', 'pattern': '*.sh', 'target': '.claude/hooks', 'harness': 'claude'}
    item.update(mapping)
    return {'version': 1, 'files': [item], 'symlinks': []}


def test_manifest_os_key_validated():
    assert validate_manifest(manifest(os='posix'))['files'][0]['os'] == 'posix'
    with pytest.raises(HubError):
        validate_manifest(manifest(os='amiga'))


def test_posix_only_mapping_is_omitted_for_windows(tmp_path):
    (tmp_path / 'claude-home/hooks').mkdir(parents=True)
    (tmp_path / 'claude-home/hooks/a.sh').write_text('#!/bin/sh\n')
    parsed = validate_manifest(manifest(os='posix'))
    assert [m.target for m in collect(tmp_path, parsed, ['claude'])[0]] == ['.claude/hooks/a.sh']
    assert collect(tmp_path, parsed, ['claude'], os_name='windows') == ([], [])
    parsed = validate_manifest(manifest(os='posix', mode='exclusive'))
    assert exclusive_dirs(parsed, ['claude'], os_name='windows') == []


def test_real_manifest_omits_bash_hooks_for_windows_hosts():
    posix = json.loads(build_bundle(ROOT, dict(WIN_PROFILE, os='posix', home='/home/example',
                                               kstack_root='/home/example/Code/kstack'), 1,
                                    '2026-01-01T00:00:00Z').raw)['managed']
    win = json.loads(build_bundle(ROOT, WIN_PROFILE, 1, '2026-01-01T00:00:00Z').raw)['managed']
    assert any(f['target'].endswith('.sh') for f in posix['files'])
    assert not any(f['target'].endswith('.sh') for f in win['files'])
    assert '.claude/RTK.md' in {f['target'] for f in win['files']}
    assert win['entries']['claude']
    for entry in win['entries']['claude']:
        assert '\\' in entry['args'][0]
        assert '/' not in entry['args'][0].replace('C:\\', '')


def test_windows_hook_entries_need_kstack_root():
    registry = json.loads((ROOT / 'hooks/registry.json').read_text(encoding='utf-8'))
    with_root, notes = render_entries(registry, ['claude'], WIN_HOME, WIN_PROFILE['kstack_root'], os_name='windows')
    assert with_root['claude'] and notes == []
    for entry in with_root['claude']:
        assert '/' not in entry['args'][0].replace('C:\\', '')
    without_root, notes = render_entries(registry, ['claude'], WIN_HOME, os_name='windows')
    assert without_root['claude'] == []
    assert any('kstack_root' in n for n in notes)


def test_bundle_passes_windows_flag_to_validate_tar(monkeypatch):
    import kstack_hub.bundle as bundle_module
    real = bundle_module.protocol.validate_tar
    seen = []

    def spy(data, **kwargs):
        seen.append(kwargs.get('windows'))
        return real(data, **kwargs)

    monkeypatch.setattr(bundle_module.protocol, 'validate_tar', spy)
    build_bundle(ROOT, WIN_PROFILE, 1, '2026-01-01T00:00:00Z')
    build_bundle(ROOT, dict(WIN_PROFILE, os='posix', home='/home/example',
                            kstack_root='/home/example/Code/kstack'), 1, '2026-01-01T00:00:00Z')
    assert seen == [True, False]


def test_manifest_windows_dedupes_targets_case_insensitively(tmp_path):
    (tmp_path / 'r1').mkdir()
    (tmp_path / 'r2').mkdir()
    (tmp_path / 'r1/a.txt').write_text('one\n')
    (tmp_path / 'r2/a.txt').write_text('two\n')
    manifest = {'version': 1, 'symlinks': [], 'files': [
        {'root': 'r1', 'pattern': '*.txt', 'target': '.claude/hooks/X'},
        {'root': 'r2', 'pattern': '*.txt', 'target': '.claude/hooks/x'},
    ]}
    parsed = validate_manifest(manifest)
    assert [m.target for m in collect(tmp_path, parsed)[0]] == ['.claude/hooks/X/a.txt', '.claude/hooks/x/a.txt']
    with pytest.raises(HubError):
        collect(tmp_path, parsed, os_name='windows')


def test_manifest_rejects_symlink_mappings_for_windows(tmp_path):
    (tmp_path / 'r').mkdir()
    (tmp_path / 'r/a.txt').write_text('x\n')
    parsed = validate_manifest({'version': 1, 'files': [], 'symlinks': [
        {'root': 'r', 'pattern': '*.txt', 'target': '.claude/links'},
    ]})
    assert [m.target for m in collect(tmp_path, parsed)[1]] == ['.claude/links/a.txt']
    with pytest.raises(HubError):
        collect(tmp_path, parsed, os_name='windows')
    posix_only = validate_manifest({'version': 1, 'files': [], 'symlinks': [
        {'root': 'r', 'pattern': '*.txt', 'target': '.claude/links', 'os': 'posix'},
    ]})
    assert collect(tmp_path, posix_only, os_name='windows') == ([], [])



def test_every_real_mapping_that_needs_bash_is_marked_posix():
    for kind in ('files', 'symlinks'):
        for mapping in load_manifest(ROOT / 'hub/bundle.json')[kind]:
            if mapping['pattern'].endswith('.sh'):
                assert mapping['os'] == 'posix'


def test_inventory_input_not_mutated():
    data = windows()
    before = copy.deepcopy(data)
    validate_inventory(data)
    assert data == before and KEY
