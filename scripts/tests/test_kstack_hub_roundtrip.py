"""End to end: kstack-hub renders and signs, kstack-apply installs into a tmp HOME."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('kstack-hub CLI imports its store, which uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hub_fixtures import PI_ONLY_MANIFEST  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(mode)


@pytest.fixture
def hub(tmp_path):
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

    repo = tmp_path / 'repo'
    write(repo / 'pi/extensions/alpha.ts', b'alpha\n')
    write(repo / 'pi/extensions/run.ts', b'#!/bin/sh\n', 0o755)
    write(repo / 'pi/extensions/beta.ts', b'beta\n')
    write(repo / 'pi/extensions/router.ts', b'export {}\n')
    write(repo / 'hub/bundle.json', PI_ONLY_MANIFEST)
    registry = {'version': 1, 'hooks': [{
        'id': 'fixture-stop', 'event': 'stop', 'harnesses': ['claude', 'codex', 'pi'],
        'command': '$HOME/.local/bin/fixture-hook --provider {harness}', 'timeout_sec': 5, 'fail_open': True}]}
    write(repo / 'hooks/registry.json', json.dumps(registry).encode())
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps({'host': 'main-host', 'home': str(home), 'harnesses': ['claude', 'codex', 'pi']}))

    def render(generation, op='apply'):
        out = tmp_path / f'bundle-{generation}.kstack'
        proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-hub'), 'render', '--repo', str(repo),
                               '--profile', str(profile), '--generation', str(generation),
                               '--issued-at', '2026-01-01T00:00:00Z', '--op', op,
                               '--signing-key', str(key), '--out', str(out)],
                              capture_output=True, env=env)
        assert proc.returncode == 0, proc.stderr.decode()
        return out, proc

    def apply(bundle):
        proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-apply')], input=bundle.read_bytes(),
                              capture_output=True, env=env)
        return proc, json.loads(proc.stdout)

    render.home, render.repo, render.env, render.key = home, repo, env, key
    return render, apply


def test_render_apply_then_prune(hub):
    render, apply = hub
    home = render.home
    bundle, proc = render(1)
    summary = json.loads(proc.stdout)
    assert summary['files'] == 4 and any('pi' in note for note in summary['notes'])
    assert 'BEGIN' not in proc.stdout.decode() + proc.stderr.decode()
    proc, result = apply(bundle)
    assert proc.returncode == 0, result
    assert (home / '.pi/agent/extensions/alpha.ts').read_bytes() == b'alpha\n'
    assert (home / '.pi/agent/extensions/run.ts').stat().st_mode & 0o111
    assert (home / '.pi/agent/extensions/beta.ts').exists()
    assert (home / '.pi/agent/extensions/router.ts').read_bytes() == b'export {}\n'
    command = shlex.join([f'{home}/.local/bin/fixture-hook', '--provider', 'claude']) + ' || :'
    assert command in (home / '.claude/settings.json').read_text()
    codex = shlex.join([f'{home}/.local/bin/fixture-hook', '--provider', 'codex']) + ' || :'
    assert codex in (home / '.codex/hooks.json').read_text()

    (render.repo / 'pi/extensions/beta.ts').unlink()
    bundle, _ = render(2)
    proc, result = apply(bundle)
    assert proc.returncode == 0, result
    assert not (home / '.pi/agent/extensions/beta.ts').exists()
    assert (home / '.pi/agent/extensions/alpha.ts').exists()


def test_status_roundtrip_and_inspect(hub):
    render, apply = hub
    bundle, _ = render(1, op='status')
    proc, result = apply(bundle)
    assert proc.returncode == 0 and result['ok']
    bundle, _ = render(5)
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-hub'), 'inspect', str(bundle)],
                          capture_output=True, env=render.env)
    assert proc.returncode == 0, proc.stderr.decode()
    shown = json.loads(proc.stdout)
    assert shown['header']['generation'] == 5
    assert 'pi/extensions/alpha.ts' in shown['members']


def test_render_to_stdout_matches_file(hub):
    render, _ = hub
    bundle, _ = render(3)
    args = [sys.executable, str(ROOT / 'scripts/kstack-hub'), 'render', '--repo', str(render.repo),
            '--profile', str(render.repo.parent / 'profile.json'), '--generation', '3',
            '--issued-at', '2026-01-01T00:00:00Z', '--signing-key', str(render.key)]
    proc = subprocess.run(args, capture_output=True, env=render.env)
    assert proc.returncode == 0, proc.stderr.decode()
    # signatures are deterministic for ed25519, so the envelope is byte-identical
    assert proc.stdout == bundle.read_bytes()
    assert json.loads(proc.stderr)['generation'] == 3


def test_signing_key_from_env_and_missing_key(hub):
    render, _ = hub
    base = [sys.executable, str(ROOT / 'scripts/kstack-hub'), 'render', '--repo', str(render.repo),
            '--profile', str(render.repo.parent / 'profile.json'), '--generation', '1',
            '--issued-at', '2026-01-01T00:00:00Z', '--out', str(render.repo.parent / 'x.kstack')]
    proc = subprocess.run(base, capture_output=True, env=dict(render.env, KSTACK_HUB_SIGNING_KEY=str(render.key)))
    assert proc.returncode == 0, proc.stderr.decode()
    proc = subprocess.run(base, capture_output=True, env=render.env)
    assert proc.returncode != 0
    proc = subprocess.run(base + ['--signing-key', str(render.repo / 'nope')], capture_output=True, env=render.env)
    assert proc.returncode != 0 and b'signing failed' in proc.stderr
