"""Static checks on hub/Dockerfile: it is never built in the test suite."""
import json
import re
from pathlib import Path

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
    paths = set()
    for word, rest in _instructions():
        if word == 'COPY':
            parts = [p for p in rest.split() if not p.startswith('--')]
            paths.update(p.rstrip('/') for p in parts[:-1])
    return paths


def test_entrypoint_runs_serve():
    entry = [rest for word, rest in _instructions() if word == 'ENTRYPOINT']
    assert entry and json.loads(entry[-1]) == ['python3', 'scripts/kstack-hub', 'serve']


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
    needed = {'scripts', 'hub', 'hooks/registry.json'} | {entry['root'] for entry in manifest['files']}
    missing = {path for path in needed
               if not any(path == c or path.startswith(c + '/') for c in copied)}
    assert not missing, f'not copied into the image: {sorted(missing)}'


def test_dockerignore_keeps_secrets_and_state_out():
    ignore = (ROOT / 'hub/Dockerfile.dockerignore').read_text(encoding='utf-8').split()
    assert '**' in ignore or '*' in ignore, 'dockerignore must default-deny'
    assert not any(re.search(r'\.env$|key', line) and line.startswith('!') for line in ignore)
