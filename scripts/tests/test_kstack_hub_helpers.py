"""The hub ships the splicedock helpers into ~/.local/bin, with kstack_env alongside so they run installed."""
from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from posix_marks import MODES, SYMLINKS  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ('splicedock-headers', 'splicedock-token-sync', 'codex-splicedock')
LIB_TARGET = '.local/share/kstack/lib/kstack_env.py'
ISSUED = '2026-01-01T00:00:00Z'


def _build(repo, os_name='posix', harnesses=('pi',), home='/home/example'):
    from kstack_hub.bundle import build_bundle
    profile = {'host': 'main-host', 'home': home, 'harnesses': list(harnesses), 'os': os_name}
    return build_bundle(repo, profile, 1, ISSUED)


@pytest.fixture(scope='module')
def repo(tmp_path_factory):
    """The real manifest and helper sources, plus the generated roots the hub build step normally renders."""
    dest = tmp_path_factory.mktemp('repo')
    for name in ('hub/bundle.json', 'hooks/registry.json'):
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, dest / name)
    for name in ('splicedock', 'scripts/lib', 'claude-home', 'pi/extensions', 'opencode/agent'):
        shutil.copytree(ROOT / name, dest / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name, leaf in (('claude', 'CLAUDE.md'), ('codex', 'AGENTS.md'), ('pi', 'AGENTS.md')):
        (dest / 'hub/rendered' / name).mkdir(parents=True)
        (dest / 'hub/rendered' / name / leaf).write_text('x\n', encoding='utf-8')
    return dest


def _members(bundle):
    with tarfile.open(fileobj=io.BytesIO(bundle.tar)) as tar:
        return {m.name: m for m in tar.getmembers()}


def _targets(bundle):
    return {item['target']: item['source'] for item in bundle.managed['files']} if hasattr(bundle, 'managed') else None


def _manifest():
    return json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))


def test_the_manifest_maps_the_three_helpers_into_local_bin_for_posix_only():
    rows = [m for m in _manifest()['files'] if m['target'] == '.local/bin']
    assert sorted(m['pattern'] for m in rows) == sorted(HELPERS)
    assert all(m['root'] == 'splicedock' and m.get('os') == 'posix' and m.get('mode') is None for m in rows)


def test_the_manifest_ships_kstack_env_next_to_them():
    rows = [m for m in _manifest()['files'] if m['target'] == '.local/share/kstack/lib']
    assert [(m['root'], m['pattern'], m.get('os')) for m in rows] == [('scripts/lib', 'kstack_env.py', 'posix')]


def test_the_todo_no_longer_lists_the_helpers_as_pending():
    todo = ' '.join(_manifest()['todo'])
    assert 'splicedock-headers imports scripts/lib/kstack_env relative to its resolved path, which the installed release does not carry' not in todo


def test_a_posix_bundle_carries_the_helpers_and_kstack_env(repo):
    members = _members(_build(repo))
    for name in HELPERS:
        assert f'splicedock/{name}' in members
    assert 'scripts/lib/kstack_env.py' in members


def test_a_windows_bundle_carries_none_of_them(repo):
    bundle = _build(repo, os_name='windows', home='C:/Users/example')
    members = _members(bundle)
    assert not [name for name in members if name.startswith('splicedock/')]
    assert 'scripts/lib/kstack_env.py' not in members


@MODES
def test_the_helpers_are_executable_in_the_bundle(repo):
    members = _members(_build(repo))
    for name in HELPERS:
        assert members[f'splicedock/{name}'].mode & 0o111, name
    assert not members['scripts/lib/kstack_env.py'].mode & 0o111


def test_no_token_value_or_token_file_is_bundled(repo):
    bundle = _build(repo)
    members = _members(bundle)
    assert not [name for name in members if 'token' in name.lower() and not name.endswith('splicedock-token-sync')]
    with tarfile.open(fileobj=io.BytesIO(bundle.tar)) as tar:
        for name in HELPERS:
            assert tar.extractfile(f'splicedock/{name}').read() == (ROOT / 'splicedock' / name).read_bytes()


@MODES
def test_the_headers_helper_runs_from_an_installed_layout(tmp_path):
    """A copy in ~/.local/bin, kstack_env in ~/.local/share/kstack/lib and nothing else of the checkout."""
    home = tmp_path / 'home'
    (home / '.local/bin').mkdir(parents=True)
    (home / '.local/share/kstack/lib').mkdir(parents=True)
    shutil.copy(ROOT / 'splicedock/splicedock-headers', home / '.local/bin/splicedock-headers')
    shutil.copy(ROOT / 'scripts/lib/kstack_env.py', home / '.local/share/kstack/lib/kstack_env.py')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'SPLICEDOCK_', 'CLAUDE_'))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
               CLAUDE_CODE_MCP_SERVER_URL='http://localhost:8788/mcp')
    proc = subprocess.run([sys.executable, str(home / '.local/bin/splicedock-headers')], env=env,
                          capture_output=True, text=True, encoding='utf-8')
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {}


def test_the_headers_helper_reports_a_missing_kstack_env_instead_of_a_traceback(tmp_path):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    shutil.copy(ROOT / 'splicedock/splicedock-headers', bin_dir / 'splicedock-headers')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'SPLICEDOCK_'))}
    env['HOME'] = str(tmp_path)
    proc = subprocess.run([sys.executable, str(bin_dir / 'splicedock-headers')], env=env,
                          capture_output=True, text=True, encoding='utf-8')
    assert proc.returncode != 0 and 'kstack_env' in proc.stderr
    assert 'Traceback' not in proc.stderr


# --- render + apply into a tmp HOME -----------------------------------------------------------

@pytest.fixture
def roundtrip(tmp_path, repo):
    if sys.platform == 'win32' or not shutil.which('ssh-keygen'):
        pytest.skip('needs posix and ssh-keygen')
    home = tmp_path / 'home'
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'SSH_'))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(tmp_path / 'config'), XDG_STATE_HOME=str(tmp_path / 'state'))
    key = tmp_path / 'hub_key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True, env=env)
    allowed = tmp_path / 'allowed'
    allowed.write_text('kstack-hub ' + key.with_suffix('.pub').read_text(encoding='utf-8'), encoding='utf-8')
    env.update(KSTACK_HOST_ID='main-host', KSTACK_APPLY_ALLOWED_SIGNERS=str(allowed),
               KSTACK_APPLY_STATE_DIR=str(tmp_path / 'apply'))
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps({'host': 'main-host', 'home': str(home), 'harnesses': ['pi']}), encoding='utf-8')
    out = tmp_path / 'bundle.kstack'
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-hub'), 'render', '--repo', str(repo),
                           '--profile', str(profile), '--generation', '1', '--issued-at', ISSUED,
                           '--op', 'apply', '--signing-key', str(key), '--out', str(out)],
                          capture_output=True, env=env)
    assert proc.returncode == 0, proc.stderr.decode()

    def apply():
        done = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-apply')], input=out.read_bytes(),
                              capture_output=True, env=env)
        return done, json.loads(done.stdout)

    return home, apply


@MODES
def test_apply_installs_the_helpers_executable_and_kstack_env_beside_them(roundtrip):
    home, apply = roundtrip
    done, result = apply()
    assert done.returncode == 0, result
    for name in HELPERS:
        path = home / '.local/bin' / name
        assert path.read_bytes() == (ROOT / 'splicedock' / name).read_bytes()
        assert path.stat().st_mode & 0o111, name
    lib = home / LIB_TARGET
    assert lib.read_bytes() == (ROOT / 'scripts/lib/kstack_env.py').read_bytes()
    assert not (home / '.config/splicedock').exists()


@SYMLINKS
def test_an_install_sh_symlink_at_a_helper_path_is_never_written_through(roundtrip, tmp_path):
    home, apply = roundtrip
    checkout = tmp_path / 'checkout-copy'
    checkout.write_bytes(b'#!/bin/sh\necho checkout\n')
    link = home / '.local/bin/splicedock-headers'
    link.parent.mkdir(parents=True)
    link.symlink_to(checkout)
    done, result = apply()
    assert checkout.read_bytes() == b'#!/bin/sh\necho checkout\n'
    # the receiver refuses a symlinked target: nothing is written and the link stays for install.sh
    assert done.returncode != 0 and result['ok'] is False
    assert result['applied']['written'] == [] and link.is_symlink()
    assert not (home / LIB_TARGET).exists()


@MODES
@pytest.mark.parametrize(('owned', 'linked'), [('1', False), ('', True)])
def test_install_sh_leaves_hub_owned_helpers_alone(tmp_path, owned, linked):
    env = {k: v for k, v in os.environ.items() if not k.startswith('KSTACK_')}
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / 'config'), KSTACK_HUB_OWNS_HELPERS=owned)
    proc = subprocess.run(['bash', str(ROOT / 'splicedock/install.sh')], env=env, capture_output=True, text=True,
                          encoding='utf-8')
    assert proc.returncode == 0, proc.stderr
    for name in HELPERS:
        assert (tmp_path / '.local/bin' / name).is_symlink() is linked
    assert (tmp_path / '.local/bin/splicedock-stdio').is_symlink()


def _install(tmp_path, *, env_extra=None, conf=None):
    """Run install.sh the way agents-sync.sh does: plain `bash`, no flag in the env."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('KSTACK_')}
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / 'config'), **(env_extra or {}))
    if conf is not None:
        (tmp_path / 'config/kstack').mkdir(parents=True)
        (tmp_path / 'config/kstack/env').write_text(conf, encoding='utf-8')
    proc = subprocess.run(['bash', 'splicedock/install.sh'], cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding='utf-8')
    assert proc.returncode == 0, proc.stderr
    return tmp_path / '.local/bin'


@MODES
@pytest.mark.parametrize(('conf', 'linked'), [
    ('KSTACK_HUB_OWNS_HELPERS=1\n', False),
    ('# comment\nKSTACK_HUB_OWNS_HELPERS="1"\r\n', False),
    ('KSTACK_HUB_OWNS_HELPERS=0\n', True),
    ('KSTACK_HUB_OWNS_HOOKS=1\n', True),
    (None, True),
])
def test_install_sh_reads_the_flag_from_the_kstack_env_file(tmp_path, conf, linked):
    bin_dir = _install(tmp_path, conf=conf)
    for name in HELPERS:
        assert (bin_dir / name).is_symlink() is linked
    assert (bin_dir / 'splicedock-stdio').is_symlink()


@MODES
def test_install_sh_finds_host_tools_from_any_cwd(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith('KSTACK_')}
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / 'config'))
    (tmp_path / 'config/kstack').mkdir(parents=True)
    (tmp_path / 'config/kstack/env').write_text('KSTACK_HUB_OWNS_HELPERS=1\n', encoding='utf-8')
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    proc = subprocess.run(['bash', str(ROOT / 'splicedock/install.sh')], cwd=elsewhere, env=env, capture_output=True,
                          text=True, encoding='utf-8')
    assert proc.returncode == 0, proc.stderr
    assert not any((tmp_path / '.local/bin' / n).is_symlink() for n in HELPERS)


@MODES
@pytest.mark.parametrize(('env', 'expected'), [({}, False), ({'KSTACK_HUB_OWNS_HELPERS': '1'}, True),
                                               ({'KSTACK_HUB_OWNS_HELPERS': 'yes'}, False),
                                               ({'KSTACK_HUB_OWNS_HOOKS': '1'}, False)])
def test_hub_owns_helpers_shell_helper(tmp_path, env, expected):
    full = {k: v for k, v in os.environ.items() if not k.startswith('KSTACK_')}
    full.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / 'config'), **env)
    proc = subprocess.run(['bash', '-c', '. scripts/lib/host-tools.sh; hub_owns_helpers'], cwd=ROOT, env=full,
                          capture_output=True, text=True)
    assert (proc.returncode == 0) is expected


def test_env_example_documents_the_helpers_flag():
    assert '#KSTACK_HUB_OWNS_HELPERS=1' in (ROOT / 'config/kstack.env.example').read_text(encoding='utf-8')
