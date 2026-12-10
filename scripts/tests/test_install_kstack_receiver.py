"""scripts/install-kstack-receiver: installs the receiver for one user, in a temp HOME."""
import base64
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
INSTALLER = SCRIPTS / 'install-kstack-receiver'
BLOB = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes(range(32))
HUB_KEY = 'ssh-ed25519 ' + base64.b64encode(BLOB).decode()
PUSH_BLOB = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes(range(1, 33))
PUSH_KEY = 'ssh-ed25519 ' + base64.b64encode(PUSH_BLOB).decode()


@pytest.fixture
def home(tmp_path):
    path = tmp_path / 'home'
    path.mkdir()
    return path


def run(home, *extra, hub_key=HUB_KEY, push_key=PUSH_KEY, host_id='main-host', check=True):
    args = [sys.executable, str(INSTALLER), '--host-id', host_id, '--hub-key', hub_key, '--push-key', push_key]
    env = {'PATH': os.environ['PATH'], 'HOME': str(home)}
    proc = subprocess.run(args + list(extra), env=env, capture_output=True, text=True, timeout=30)
    if check:
        assert proc.returncode == 0, proc.stderr
    return proc


def tree(home):
    return sorted(str(p.relative_to(home)) for p in home.rglob('*'))


def launcher(home):
    return home / '.local/bin/kstack-apply'


def test_installs_receiver_launcher_signers_and_env(home):
    run(home)
    link = launcher(home)
    assert link.is_symlink()
    target = link.resolve()
    assert target.parent.parent == (home / '.local/share/kstack/receiver').resolve()
    assert os.access(target, os.X_OK)
    assert (target.parent / 'kstack_apply/__main__.py').is_file()
    assert (target.parent / 'lib/kstack_env.py').is_file()
    assert not list(target.parent.rglob('__pycache__'))
    signers = home / '.config/kstack/allowed_signers'
    assert signers.read_text() == f'kstack-hub namespaces="kstack-bundle" {HUB_KEY}\n'
    assert signers.stat().st_mode & 0o777 == 0o600
    env = (home / '.config/kstack/env').read_text().splitlines()
    assert 'KSTACK_HOST_ID=main-host' in env
    assert f'KSTACK_APPLY_ALLOWED_SIGNERS={signers}' in env


def test_installed_launcher_runs_the_receiver(home):
    run(home)
    proc = subprocess.run([str(launcher(home))], input=b'', capture_output=True, timeout=30,
                          env={'PATH': os.environ['PATH'], 'HOME': str(home),
                               'XDG_STATE_HOME': str(home / 'state')})
    assert b'"ok"' in proc.stdout


def test_prints_authorized_keys_line_and_installs_none(home):
    proc = run(home)
    line = f'command="{launcher(home)}",restrict {PUSH_KEY} kstack-hub-push'
    assert line in proc.stdout.splitlines()
    assert not (home / '.ssh').exists()


def test_env_keeps_other_keys_and_replaces_ours(home):
    cfg = home / '.config/kstack'
    cfg.mkdir(parents=True)
    (cfg / 'env').write_text('# note\nOTHER=1\nexport KSTACK_HOST_ID=old-host\nKSTACK_BACKUP_KEEP=3\n')
    run(home)
    lines = (cfg / 'env').read_text().splitlines()
    assert '# note' in lines and 'OTHER=1' in lines and 'KSTACK_BACKUP_KEEP=3' in lines
    assert sum(1 for line in lines if 'KSTACK_HOST_ID' in line) == 1
    assert 'KSTACK_HOST_ID=main-host' in lines
    assert not any('old-host' in line for line in lines)


def test_idempotent(home):
    first = run(home)
    snapshot = {p: p.read_bytes() for p in home.rglob('*') if p.is_file()}
    target = launcher(home).resolve()
    second = run(home)
    assert {p: p.read_bytes() for p in home.rglob('*') if p.is_file()} == snapshot
    assert launcher(home).resolve() == target
    assert first.stdout.splitlines()[-1] == second.stdout.splitlines()[-1]
    assert 'unchanged' in second.stdout


def test_dry_run_prints_actions_and_writes_nothing(home):
    proc = run(home, '--dry-run')
    assert tree(home) == []
    assert 'would' in proc.stdout
    assert str(launcher(home)) in proc.stdout
    assert f'restrict {PUSH_KEY} kstack-hub-push' in proc.stdout


def test_changed_hub_key_replaces_allowed_signers(home):
    run(home)
    other = 'ssh-ed25519 ' + base64.b64encode(PUSH_BLOB).decode()
    run(home, hub_key=other)
    assert (home / '.config/kstack/allowed_signers').read_text().endswith(other + '\n')


def test_launcher_swap_is_atomic_replace(home):
    run(home)
    old = launcher(home).resolve()
    stale = home / '.local/bin/kstack-apply'
    stale.unlink()
    stale.write_text('stale regular file')
    run(home)
    assert launcher(home).is_symlink() and launcher(home).resolve() == old
    assert not [p for p in (home / '.local/bin').iterdir() if p.name != 'kstack-apply']


@pytest.mark.parametrize('kwargs', [
    {'hub_key': 'not a key'},
    {'hub_key': HUB_KEY + '\nssh-ed25519 AAAA'},
    {'hub_key': 'command="x" ' + HUB_KEY},
    {'push_key': 'ssh-ed25519'},
    {'push_key': PUSH_KEY + '" evil'},
    {'host_id': 'Bad Host'},
    {'host_id': ''},
], ids=lambda v: repr(v)[:30])
def test_rejects_bad_arguments_and_writes_nothing(home, kwargs):
    proc = run(home, check=False, **kwargs)
    assert proc.returncode != 0
    assert tree(home) == []
