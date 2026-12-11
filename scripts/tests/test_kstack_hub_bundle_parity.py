"""Bundle parity: the real hub/bundle.json carries the static files agents:sync installs.

Builds from this repository with fixture profile values only, and installs into a tmp HOME.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

from kstack_hub.bundle import build_bundle  # noqa: E402
from kstack_hub.manifest import exclusive_dirs, load_manifest  # noqa: E402

PROFILE = {'host': 'main-host', 'home': '/home/example', 'harnesses': ['claude', 'codex', 'pi']}
RULES = sorted(p.relative_to(ROOT / 'claude-home/rules').as_posix()
               for p in (ROOT / 'claude-home/rules').rglob('*.md'))


def targets(managed, kind='files'):
    return {item['target'] for item in managed[kind]}


@pytest.fixture(scope='module')
def managed():
    """The authoritative bundle: subscription flag on."""
    return json.loads(build_bundle(ROOT, PROFILE, 1, '2026-01-01T00:00:00Z', plugins=True).raw)['managed']


@pytest.fixture(scope='module')
def managed_off():
    return json.loads(build_bundle(ROOT, PROFILE, 1, '2026-01-01T00:00:00Z').raw)['managed']


def test_claude_home_static_files_are_in_the_bundle(managed):
    files = targets(managed)
    assert {'.claude/hooks/rtk-rewrite.sh', '.claude/hooks/ov-mirror-reminder.sh',
            '.claude/hooks/paperclip-inbox.sh', '.claude/RTK.md',
            '.claude/hooks/.rtk-hook.sha256'} <= files
    assert '.pi/agent/extensions/jev-router.ts' in files


def test_every_vendored_rule_including_nested_ones_is_in_the_bundle(managed):
    assert len(RULES) == 44 and any('/' in rule for rule in RULES)
    assert {'.claude/rules/' + rule for rule in RULES} == {t for t in targets(managed) if t.startswith('.claude/rules/')}


def test_claude_hooks_and_rules_are_the_exclusive_dirs_and_nothing_targets_skills(managed):
    assert managed['exclusive'] == ['.claude/hooks', '.claude/rules']
    every = targets(managed) | targets(managed, 'symlinks')
    assert not any(PurePosixPath(t).parts[:2] == ('.claude', 'skills') for t in every)


def test_flag_off_keeps_hooks_additive_and_only_rules_exclusive(managed_off):
    assert managed_off['exclusive'] == ['.claude/rules']
    assert 'settings' not in managed_off
    assert '.claude/hooks/rtk-rewrite.sh' in targets(managed_off)  # static files still ship


def test_claude_mappings_are_claude_only():
    manifest = load_manifest(ROOT / 'hub/bundle.json')
    for mapping in manifest['files'] + manifest['symlinks']:
        if mapping['target'].startswith('.claude'):
            assert mapping['harness'] == 'claude', mapping
    assert exclusive_dirs(manifest, ['pi']) == []
    pi_only = json.loads(build_bundle(ROOT, dict(PROFILE, harnesses=['pi']), 1, '2026-01-01T00:00:00Z').raw)['managed']
    assert not any(t.startswith('.claude') for t in targets(pi_only)) and 'exclusive' not in pi_only


@pytest.mark.skipif(os.name == 'nt', reason='NTFS has no exec bit; the hub renders in a Linux container')
def test_hook_scripts_keep_their_exec_bit():
    for name in ('rtk-rewrite.sh', 'ov-mirror-reminder.sh', 'paperclip-inbox.sh'):
        assert os.stat(ROOT / 'claude-home/hooks' / name).st_mode & 0o100


def test_rtk_hook_digest_pins_the_vendored_hook():
    hook = ROOT / 'claude-home/hooks/rtk-rewrite.sh'
    line = f'{hashlib.sha256(hook.read_bytes()).hexdigest()}  rtk-rewrite.sh\n'
    assert (ROOT / 'claude-home/hooks/.rtk-hook.sha256').read_text(encoding='utf-8') == line


def test_settings_json_hooks_key_is_what_the_bundle_replaces(managed):
    settings = json.loads((ROOT / 'claude-home/settings.json').read_text(encoding='utf-8'))
    assert managed['settings']['claude']['mode'] == 'keys'
    assert managed['settings']['claude']['keys']['hooks'] == settings['hooks']


@pytest.fixture
def lab(tmp_path):
    return make_lab(tmp_path, True)


@pytest.fixture
def lab_off(tmp_path):
    return make_lab(tmp_path, False)


def make_lab(tmp_path, plugins):
    if not shutil.which('ssh-keygen'):
        pytest.skip('ssh-keygen is required for the round trip')
    home = tmp_path / 'home'
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'SSH_'))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(tmp_path / 'config'), XDG_STATE_HOME=str(tmp_path / 'state'))
    key = tmp_path / 'hub_key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True, env=env)
    allowed = tmp_path / 'allowed'
    allowed.write_text('kstack-hub ' + key.with_suffix('.pub').read_text())
    env.update(KSTACK_HOST_ID='main-host', KSTACK_APPLY_ALLOWED_SIGNERS=str(allowed),
               KSTACK_APPLY_STATE_DIR=str(tmp_path / 'apply'))
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps(dict(PROFILE, home=str(home))))
    out = tmp_path / 'bundle.kstack'
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-hub'), 'render', '--repo', str(ROOT),
                           '--profile', str(profile), '--generation', '1', '--issued-at', '2026-01-01T00:00:00Z',
                           '--signing-key', str(key), '--out', str(out)] + (['--plugins'] if plugins else []), capture_output=True, env=env)
    assert proc.returncode == 0, proc.stderr.decode()
    return home, env, out, tmp_path / 'apply'


@pytest.mark.skipif(os.name == 'nt', reason='runs the kstack-hub CLI, whose store uses fcntl (Linux container only)')
def test_apply_prunes_strays_in_claude_rules_and_claude_hooks(lab):
    home, env, bundle, state = lab
    stray = home / '.claude/rules/hand-written.md'
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b'stray rule\n')
    digest = home / '.claude/hooks/.rtk-hook.sha256'
    digest.parent.mkdir(parents=True)
    digest.write_bytes(b'generated by claude-home.py\n')
    other_hook = home / '.claude/hooks/other-tool.sh'
    other_hook.write_bytes(b'#!/bin/sh\n')
    settings = home / '.claude/settings.json'
    settings.write_text(json.dumps({'model': 'x', 'permissions': {'allow': ['Read']}, 'hooks': {'Stop': []},
                                    'enabledPlugins': {'a@b': True}}), encoding='utf-8')

    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-apply')], input=bundle.read_bytes(),
                          capture_output=True, env=env)
    result = json.loads(proc.stdout)
    assert proc.returncode == 0, result

    assert not stray.exists()
    assert str(stray) in result['applied']['pruned']
    saved = [p.read_bytes() for p in (state / 'backups').rglob('*') if p.is_file()]
    assert b'stray rule\n' in saved
    assert digest.read_bytes() == (ROOT / 'claude-home/hooks/.rtk-hook.sha256').read_bytes()
    assert not other_hook.exists() and str(other_hook) in result['applied']['pruned']
    after = json.loads(settings.read_text(encoding='utf-8'))
    assert after['model'] == 'x' and after['permissions'] == {'allow': ['Read']}
    assert after['hooks'] == json.loads((ROOT / 'claude-home/settings.json').read_text(encoding='utf-8'))['hooks']
    manifest = json.loads((ROOT / 'plugins/manifest.json').read_text(encoding='utf-8'))['claude']['plugins']
    assert after['enabledPlugins'] == {pid: spec['enabled'] for pid, spec in manifest.items()}  # flag on: hub-owned
    for rule in RULES:
        assert (home / '.claude/rules' / rule).read_bytes() == (ROOT / 'claude-home/rules' / rule).read_bytes()
    assert (home / '.claude/RTK.md').read_bytes() == (ROOT / 'claude-home/RTK.md').read_bytes()
    assert (home / '.claude/hooks/rtk-rewrite.sh').stat().st_mode & 0o100
    assert not (home / '.claude/skills').exists()


@pytest.mark.skipif(os.name == 'nt', reason='runs the kstack-hub CLI, whose store uses fcntl (Linux container only)')
def test_flag_off_apply_keeps_extra_hooks_and_hook_files(lab_off):
    home, env, bundle, _ = lab_off
    other_hook = home / '.claude/hooks/other-tool.sh'
    other_hook.parent.mkdir(parents=True)
    other_hook.write_bytes(b'#!/bin/sh\n')
    stray_rule = home / '.claude/rules/hand-written.md'
    stray_rule.parent.mkdir(parents=True)
    stray_rule.write_bytes(b'stray rule\n')
    settings = home / '.claude/settings.json'
    before = {'model': 'x', 'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': '$HOME/.local/bin/other stop'}]}]},
              'enabledPlugins': {'a@b': True}}
    settings.write_text(json.dumps(before), encoding='utf-8')

    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-apply')], input=bundle.read_bytes(),
                          capture_output=True, env=env)
    result = json.loads(proc.stdout)
    assert proc.returncode == 0, result

    assert other_hook.exists() and str(other_hook) not in result['applied']['pruned']
    assert not stray_rule.exists()  # rules were exclusive before the flag existed
    assert json.loads(settings.read_text(encoding='utf-8')) == before
    assert (home / '.claude/hooks/rtk-rewrite.sh').stat().st_mode & 0o100
