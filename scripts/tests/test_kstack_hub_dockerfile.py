"""Static checks on hub/Dockerfile: it is never built in the test suite."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('kstack-hub CLI imports its store, which uses fcntl and runs in a Linux container', allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / 'hub/Dockerfile'


def _instructions():
    text = DOCKERFILE.read_text(encoding='utf-8').replace('\\\n', ' ')
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            word, _, rest = line.partition(' ')
            out.append((word.upper(), rest.strip()))
    return out


def _copied():
    """Host paths the runtime (last) stage copies from the build context; --from copies come from the render stage."""
    paths = set()
    last_from = max(i for i, (word, _) in enumerate(_instructions()) if word == 'FROM')
    for word, rest in _instructions()[last_from:]:
        if word == 'COPY' and '--from=' not in rest:
            parts = [p for p in rest.split() if not p.startswith('--')]
            paths.update(p.rstrip('/') for p in parts[:-1])
    return paths


def test_entrypoint_runs_serve_under_tini():
    # tini as PID 1 reaps the ssh children reconcile spawns and forwards SIGTERM to serve.
    entry = [rest for word, rest in _instructions() if word == 'ENTRYPOINT']
    assert entry and json.loads(entry[-1]) == ['/usr/bin/tini', '--', 'python3', 'scripts/kstack-hub', 'serve']


def test_installs_tini():
    runs = ' '.join(rest for word, rest in _instructions() if word == 'RUN')
    assert 'apt-get install' in runs and ' tini' in runs


def test_runs_as_numeric_non_root_user():
    users = [rest for word, rest in _instructions() if word == 'USER']
    assert users, 'no USER instruction'
    uid = users[-1].split(':')[0]
    assert uid.isdigit() and int(uid) != 0


def test_installs_openssh_client():
    runs = ' '.join(rest for word, rest in _instructions() if word == 'RUN')
    assert 'openssh-client' in runs


def test_copies_everything_the_bundle_reads():
    copied = _copied()
    manifest = json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))
    needed = {'scripts', 'hub', 'hooks/registry.json', 'plugins/manifest.json'} | {entry['root'] for entry in manifest['files']}
    missing = {path for path in needed
               if not any(path == c or path.startswith(c + '/') for c in copied)}
    assert not missing, f'not copied into the image: {sorted(missing)}'


def test_image_does_not_carry_skills():
    """Skills are served by splicedock: neither the image nor its build context includes them."""
    assert not any(path == 'skills' or path.startswith('skills/') for path in _copied())
    ignore = (ROOT / 'hub/Dockerfile.dockerignore').read_text(encoding='utf-8').split()
    assert not any(line.startswith('!skills') for line in ignore)


def _dockerignore_rules():
    lines = (ROOT / 'hub/Dockerfile.dockerignore').read_text(encoding='utf-8').split('\n')
    return [line for line in lines if line and not line.startswith('#')]


def test_dockerignore_reincludes_only_the_hook_digest_dotfile_and_the_mcp_source():
    rules = _dockerignore_rules()
    dotted = rules.index('**/.*')
    assert rules.index('!claude-home/hooks/.rtk-hook.sha256') > dotted
    # !.rulesync/rules/ is the render stage's input, covered by its own test below
    assert sorted(r for r in rules if r.startswith('!') and ('/.' in r or r.startswith('!.'))) == [
        '!.rulesync/mcp.jsonc', '!.rulesync/rules/', '!claude-home/hooks/.rtk-hook.sha256']


def test_copies_mcp_canonical():
    """Without .rulesync/mcp.jsonc in the image the hub reads no servers and never sends managed.mcp."""
    assert '.rulesync/mcp.jsonc' in _copied()
    rules = _dockerignore_rules()
    assert rules.index('!.rulesync/mcp.jsonc') > rules.index('**/.*')


def test_dockerignore_keeps_secrets_and_state_out():
    ignore = (ROOT / 'hub/Dockerfile.dockerignore').read_text(encoding='utf-8').split()
    assert '**' in ignore or '*' in ignore, 'dockerignore must default-deny'
    assert not any(re.search(r'\.env$|key', line) and line.startswith('!') for line in ignore)


def test_image_tree_renders_the_same_bundle_as_the_repo(tmp_path):
    """Copy only what the image gets, then render from it with the default --repo."""
    if not shutil.which('ssh-keygen'):
        pytest.skip('ssh-keygen is required to sign the bundle')
    image = tmp_path / 'image'
    dots = shutil.ignore_patterns('__pycache__', '*.pyc', '.*', 'tests')

    def skip(directory, names):  # mirrors **/.* plus the re-include for the shipped digest
        keep = {'.rtk-hook.sha256'} if directory.endswith('claude-home/hooks') else set()
        return set(dots(directory, names)) - keep
    for path in _copied():
        src, dst = ROOT / path, image / path
        if src.is_dir():
            shutil.copytree(src, dst, ignore=skip, symlinks=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'SSH_'))}
    env['HOME'] = str(tmp_path)
    key = tmp_path / 'hub_key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True, env=env)
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps({'host': 'main-host', 'home': '/home/example',
                                   'harnesses': ['claude', 'codex', 'pi']}))

    def render(tree):
        out = tmp_path / f'{tree.name}.kstack'
        proc = subprocess.run([sys.executable, str(tree / 'scripts/kstack-hub'), 'render',
                               '--profile', str(profile), '--generation', '1',
                               '--issued-at', '2026-01-01T00:00:00Z', '--signing-key', str(key),
                               '--out', str(out)], capture_output=True, env=env, cwd=tmp_path)
        assert proc.returncode == 0, proc.stderr.decode()
        return json.loads(proc.stdout)

    summary = render(image)
    assert summary['files'] > 0
    assert summary == render(ROOT)


def test_source_sha_build_arg_feeds_the_environment():
    steps = _instructions()
    assert ('ARG', 'SOURCE_SHA') in steps
    env = ' '.join(rest for word, rest in steps if word == 'ENV')
    assert 'KSTACK_HUB_SOURCE_SHA=${SOURCE_SHA}' in env


def test_image_tree_builds_the_same_mcp_lists_as_the_repo(tmp_path):
    """The image tree (what the context lets through) must yield the same managed.mcp as the repo."""
    sys.path.insert(0, str(ROOT / 'scripts'))
    from kstack_hub.mcp import mcp_lists
    image = tmp_path / 'image'
    for path in _copied():
        if path.startswith('.rulesync/'):
            dst = image / path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / path, dst)
    harnesses = ['claude', 'codex']
    expected = mcp_lists(ROOT, harnesses)
    assert expected, 'the repo defines MCP servers for claude and codex'
    assert mcp_lists(image, harnesses) == expected
