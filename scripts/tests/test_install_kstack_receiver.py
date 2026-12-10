"""scripts/install-kstack-receiver: installs the receiver for one user, in a temp HOME."""
import base64
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
from pathlib import Path
import subprocess
import sys

import shlex

import pytest

if sys.platform == 'win32':
    pytest.skip('POSIX installer (sh, chmod 0600, ssh forced command); Windows uses install-kstack-receiver.ps1', allow_module_level=True)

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


def run(home, *extra, hub_key=HUB_KEY, push_key=PUSH_KEY, host_id='main-host', check=True, env_extra=None):
    args = [sys.executable, str(INSTALLER), '--host-id', host_id, '--hub-key', hub_key, '--push-key', push_key]
    env = {'PATH': os.environ['PATH'], 'HOME': str(home), **(env_extra or {})}
    proc = subprocess.run(args + list(extra), env=env, capture_output=True, text=True, timeout=30, cwd=home)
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


# --- the authorized_keys forced command ------------------------------------------------------------

def load_installer():
    loader = SourceFileLoader('install_kstack_receiver', str(INSTALLER))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


installer = load_installer()


def sshd_command(line):
    """Read command="..." the way sshd does: only \\" is unescaped, the first bare " ends it."""
    assert line.startswith('command="')
    text, out, i = line[len('command="'):], [], 0
    while text[i] != '"':
        if text[i] == '\\' and text[i + 1] == '"':
            i += 1
        out.append(text[i])
        i += 1
    return ''.join(out), text[i + 1:]


@pytest.mark.parametrize('where', ['/home/example', '/home/ex ample', "/home/it's", '/home/a"b\\c', '/home/$x;`y`'])
def test_forced_command_round_trips_through_sshd_and_the_shell(where):
    path = Path(where) / '.local/bin/kstack-apply'
    command, rest = sshd_command(installer.authorized_keys_line(path, Path(where), {}, PUSH_KEY))
    assert rest == f',restrict {PUSH_KEY} kstack-hub-push'
    assert shlex.split(command) == [str(path)]


def test_forced_command_carries_a_non_default_config_dir():
    path = Path('/home/example/.local/bin/kstack-apply')
    environ = {'XDG_CONFIG_HOME': '/home/example/my config'}
    command, _ = sshd_command(installer.authorized_keys_line(path, Path('/home/example'), environ, PUSH_KEY))
    assert shlex.split(command) == ['/usr/bin/env', 'XDG_CONFIG_HOME=/home/example/my config', str(path)]


@pytest.mark.parametrize('environ', [{}, {'XDG_CONFIG_HOME': ''}, {'XDG_CONFIG_HOME': '/home/example/.config'}])
def test_default_config_dir_adds_no_env_prefix(environ):
    path = Path('/home/example/.local/bin/kstack-apply')
    line = installer.authorized_keys_line(path, Path('/home/example'), environ, PUSH_KEY)
    assert line == f'command="{path}",restrict {PUSH_KEY} kstack-hub-push'


def test_forced_command_refuses_a_newline():
    with pytest.raises(installer.InstallError):
        installer.authorized_keys_line(Path('/home/ex\nample/kstack-apply'), Path('/home/example'), {}, PUSH_KEY)


def test_relative_config_dir_is_refused(home):
    proc = run(home, env_extra={'XDG_CONFIG_HOME': 'relative/cfg'}, check=False)
    assert proc.returncode == 1 and 'XDG_CONFIG_HOME' in proc.stderr
    assert not (home / 'relative').exists()


def run_forced_command(stdout, home):
    """Run the printed command as sshd would: through a shell, without XDG_CONFIG_HOME."""
    line = next(x for x in stdout.splitlines() if x.startswith('command="'))
    command, _ = sshd_command(line)
    env = {'PATH': os.environ['PATH'], 'HOME': str(home)}
    return subprocess.run(['sh', '-c', command], input=b'', capture_output=True, env=env, timeout=30)


def test_forced_command_finds_the_env_in_a_home_with_spaces(tmp_path):
    home = tmp_path / 'home dir'
    home.mkdir()
    proc = run_forced_command(run(home).stdout, home)
    assert b'"host":"main-host"' in proc.stdout.replace(b' ', b''), proc.stdout


def test_forced_command_finds_the_env_in_a_custom_config_dir(home, tmp_path):
    config = tmp_path / 'my config'
    proc = run(home, env_extra={'XDG_CONFIG_HOME': str(config)})
    assert (config / 'kstack/env').is_file() and not (home / '.config').exists()
    reply = run_forced_command(proc.stdout, home)
    assert b'"host":"main-host"' in reply.stdout.replace(b' ', b''), reply.stdout
