"""Phase 2b-1: the hub broadcasts the rulesync-rendered agent instruction files.

The render step (scripts/render-instructions.sh) writes hub/rendered/{claude/CLAUDE.md,
codex/AGENTS.md, pi/AGENTS.md}; hub/bundle.json maps them as plain `file` entries (protocol v1,
no receiver change). Everything here runs against temp dirs: nothing touches a real HOME.
"""
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

from kstack_apply import core  # noqa: E402
from kstack_apply.protocol import check_header, validate_tar  # noqa: E402
from kstack_hub import HubError  # noqa: E402
from kstack_hub.bundle import build_bundle  # noqa: E402

RENDER = ROOT / 'scripts/render-instructions.sh'
RENDERED = ROOT / 'hub/rendered'
# rendered path (under hub/rendered) -> (bundle target, harness)
EXPECTED = {
    'claude/CLAUDE.md': ('.claude/CLAUDE.md', 'claude'),
    'codex/AGENTS.md': ('.codex/AGENTS.md', 'codex'),
    'pi/AGENTS.md': ('.pi/agent/AGENTS.md', 'pi'),
}
PROFILE = {'host': 'main-host', 'home': '/home/example', 'harnesses': ['claude', 'codex', 'pi']}
NOW = '2026-01-01T00:00:00Z'

needs_bash = pytest.mark.skipif(shutil.which('bash') is None or sys.platform == 'win32',
                                reason='the render script is bash and runs on the Linux hub build, not natively on Windows')
needs_rulesync = pytest.mark.skipif(not (ROOT / 'node_modules/.bin/rulesync').exists(),
                                    reason='rulesync is not installed (npm ci)')


def _bundle(repo, harnesses=('claude', 'codex', 'pi'), **kw):
    return build_bundle(repo, dict(PROFILE, harnesses=list(harnesses)), 1, NOW, **kw)


def _targets(bundle):
    return {item['target'] for item in json.loads(bundle.raw)['managed']['files']}


@pytest.fixture
def repo_copy(tmp_path):
    """The parts of the repo the real manifest reads, copied so tests can edit rendered files."""
    repo = tmp_path / 'repo'
    for path in ('hub/bundle.json', 'hub/rendered', 'hooks/registry.json', 'plugins/manifest.json',
                 'pi/extensions', 'claude-home'):
        src = ROOT / path
        dst = repo / path
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    return repo


# --- the render step -------------------------------------------------------------------------------

def _fake_rulesync(tmp_path, extra=None, empty=False):
    """A stand-in `rulesync` that emits what the real one does, plus optionally an extra file."""
    body = '' if empty else 'instructions\\n'
    script = tmp_path / 'fake-rulesync'
    script.write_text(f'''#!/usr/bin/env bash
set -eu
target=""; out=""
while [ $# -gt 0 ]; do
  case "$1" in
    --targets) target="$2"; shift ;;
    -o) out="$2"; shift ;;
  esac
  shift
done
case "$target" in
  claudecode) mkdir -p "$HOME_DIR/.claude"; printf '{body}' > "$HOME_DIR/.claude/CLAUDE.md" ;;
  *) printf '{body}' > "$out/AGENTS.md" ;;
esac
if [ "$target" = claudecode ]; then
{extra or ':'}
fi
''', encoding='utf-8')
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _run_render(outdir, rs=None):
    env = dict(os.environ)
    if rs is not None:
        env['RS'] = str(rs)
    return subprocess.run(['bash', str(RENDER), str(outdir)], capture_output=True, text=True, env=env)


@needs_bash
def test_render_requires_an_outdir():
    proc = subprocess.run(['bash', str(RENDER)], capture_output=True, text=True)
    assert proc.returncode == 2 and 'usage' in proc.stderr.lower()


@needs_bash
def test_render_maps_exactly_the_three_instruction_files(tmp_path):
    out = tmp_path / 'out'
    proc = _run_render(out, _fake_rulesync(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()) == sorted(EXPECTED)


@needs_bash
def test_render_fails_on_an_unexpected_rulesync_output(tmp_path):
    extra = 'mkdir -p "$HOME_DIR/.claude/rules"; printf x > "$HOME_DIR/.claude/rules/extra.md"'
    out = tmp_path / 'out'
    proc = _run_render(out, _fake_rulesync(tmp_path, extra=extra))
    assert proc.returncode != 0
    assert 'extra.md' in proc.stderr
    assert not out.exists() or not any(out.rglob('*.md')), 'a failed render must not leave instruction files'


@needs_bash
def test_render_fails_on_an_empty_instruction_file(tmp_path):
    proc = _run_render(tmp_path / 'out', _fake_rulesync(tmp_path, empty=True))
    assert proc.returncode != 0


@needs_bash
def test_render_fails_when_rulesync_is_missing(tmp_path):
    out = tmp_path / 'out'
    proc = _run_render(out, tmp_path / 'nope')
    assert proc.returncode == 1 and 'rulesync' in proc.stderr
    assert not out.exists()


@needs_bash
def test_render_replaces_stale_output(tmp_path):
    out = tmp_path / 'out'
    (out / 'claude').mkdir(parents=True)
    (out / 'claude/stale.md').write_text('old')
    assert _run_render(out, _fake_rulesync(tmp_path)).returncode == 0
    assert not (out / 'claude/stale.md').exists()


@needs_bash
@needs_rulesync
def test_real_render_is_deterministic_and_leaks_no_render_environment(tmp_path):
    first, second = tmp_path / 'a', tmp_path / 'b'
    assert _run_render(first).returncode == 0
    assert _run_render(second).returncode == 0
    for rel in EXPECTED:
        one, two = (first / rel).read_bytes(), (second / rel).read_bytes()
        assert one == two and one.strip(), rel
        text = one.decode('utf-8')
        assert str(tmp_path) not in text and '/tmp/' not in text, f'{rel} leaks the render environment'
        assert '{{' not in text and 'undefined' not in text, f'{rel} has an unrendered placeholder'


@needs_bash
@needs_rulesync
def test_checked_in_render_matches_a_fresh_render(tmp_path):
    """hub/rendered is a build artifact: a stale local copy must be caught, not shipped."""
    if not RENDERED.is_dir():
        pytest.skip('no hub/rendered (conftest renders it when rulesync is available)')
    assert _run_render(tmp_path / 'fresh').returncode == 0
    for rel in EXPECTED:
        assert (RENDERED / rel).read_bytes() == (tmp_path / 'fresh' / rel).read_bytes(), \
            f'hub/rendered/{rel} is stale: run scripts/render-instructions.sh hub/rendered'


# --- the manifest mappings -------------------------------------------------------------------------

def test_manifest_maps_each_instruction_file_as_a_plain_file_entry():
    manifest = json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))
    found = {}
    for entry in manifest['files']:
        if entry['root'].startswith('hub/rendered/'):
            found[entry['root'][len('hub/rendered/'):] + '/' + entry['pattern']] = entry
    assert set(found) == set(EXPECTED)
    for rel, (target, harness) in EXPECTED.items():
        entry = found[rel]
        assert entry['harness'] == harness
        assert entry.get('mode', 'file') == 'file', 'instruction files must stay plain files (protocol v1)'
        assert entry['target'] + '/' + entry['pattern'] == target
        assert not entry.get('recursive', False)


def test_todo_text_says_instructions_are_done_and_mcp_config_is_next():
    manifest = json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))
    todo = ' '.join(manifest.get('todo', []))
    assert 'Phase 2b-2' in todo and 'MCP' in todo
    assert 'it needs a Node build step on the hub' not in todo


# --- the bundle ------------------------------------------------------------------------------------

def test_bundle_ships_the_instruction_files_for_each_subscribed_harness():
    targets = _targets(_bundle(ROOT))
    assert {t for t, _ in EXPECTED.values()} <= targets


def test_instruction_files_are_not_exclusive_dirs():
    managed = json.loads(_bundle(ROOT, plugins=True).raw)['managed']
    assert managed['exclusive'] == ['.claude/hooks', '.claude/rules']
    assert all(not path.startswith(('.codex', '.pi')) for path in managed['exclusive'])


@pytest.mark.parametrize('harnesses,present', [
    (('claude',), {'.claude/CLAUDE.md'}),
    (('claude', 'pi'), {'.claude/CLAUDE.md', '.pi/agent/AGENTS.md'}),
    (('claude', 'codex'), {'.claude/CLAUDE.md', '.codex/AGENTS.md'}),
    (('pi',), {'.pi/agent/AGENTS.md'}),
])
def test_a_host_gets_only_the_instruction_files_of_its_harnesses(harnesses, present):
    wanted = {t for t, _ in EXPECTED.values()}
    got = _targets(_bundle(ROOT, harnesses)) & wanted
    assert got == present


def test_host_without_codex_and_pi_gets_neither_file():
    targets = _targets(_bundle(ROOT, ('claude',)))
    assert '.codex/AGENTS.md' not in targets and '.pi/agent/AGENTS.md' not in targets


def test_bundle_contents_match_the_rendered_files():
    bundle = _bundle(ROOT)
    managed = json.loads(bundle.raw)['managed']
    with tarfile.open(fileobj=io.BytesIO(bundle.tar)) as archive:
        members = {m.name: archive.extractfile(m).read() for m in archive.getmembers() if m.isfile()}
    by_target = {item['target']: item['source'] for item in managed['files']}
    for rel, (target, _) in EXPECTED.items():
        assert members[by_target[target]] == (RENDERED / rel).read_bytes()


# --- receiver validation ---------------------------------------------------------------------------

@pytest.mark.parametrize('windows', [False, True], ids=['posix', 'windows'])
def test_receiver_accepts_every_instruction_target(tmp_path, windows):
    home = tmp_path / 'home'
    home.mkdir()
    cfg = core.Config({'HOME': str(home), 'XDG_CONFIG_HOME': str(tmp_path / 'config'),
                       'XDG_STATE_HOME': str(tmp_path / 'state')}, windows=windows)
    for target, _ in EXPECTED.values():
        resolved = cfg.target(target)
        assert resolved == Path(os.path.abspath(home / target))


@pytest.mark.parametrize('os_name', ['posix', 'windows'])
def test_receiver_validators_accept_the_bundle(os_name):
    """build_bundle already runs the receiver's validators; run them again, per OS profile."""
    bundle = build_bundle(ROOT, dict(PROFILE, os=os_name), 1, NOW)
    header = json.loads(bundle.raw)
    assert header['v'] == 1, 'no protocol bump: receivers are not upgraded for this'
    check_header(header, bundle.tar, PROFILE['host'])
    members = validate_tar(bundle.tar, windows=os_name == 'windows')
    assert members
    assert {t for t, _ in EXPECTED.values()} <= {item['target'] for item in header['managed']['files']}


# --- digest stability and failure modes ------------------------------------------------------------

def test_digest_is_stable_across_builds():
    assert _bundle(ROOT).summary['digest'] == _bundle(ROOT).summary['digest']


def test_digest_changes_when_a_rendered_file_changes(repo_copy):
    before = _bundle(repo_copy).summary['digest']
    path = repo_copy / 'hub/rendered/codex/AGENTS.md'
    path.write_bytes(path.read_bytes() + b'\nchanged\n')
    assert _bundle(repo_copy).summary['digest'] != before


def test_digest_ignores_instruction_files_of_unsubscribed_harnesses(repo_copy):
    before = _bundle(repo_copy, ('claude',)).summary['digest']
    path = repo_copy / 'hub/rendered/codex/AGENTS.md'
    path.write_bytes(path.read_bytes() + b'\nchanged\n')
    assert _bundle(repo_copy, ('claude',)).summary['digest'] == before


def test_missing_rendered_dir_fails_loudly(repo_copy):
    shutil.rmtree(repo_copy / 'hub/rendered')
    with pytest.raises(HubError, match='hub/rendered'):
        _bundle(repo_copy)


def test_a_harness_without_its_rendered_dir_is_not_required(repo_copy):
    """A pi-only host does not need the claude render: filtered mappings are never walked."""
    shutil.rmtree(repo_copy / 'hub/rendered/claude')
    assert '.pi/agent/AGENTS.md' in _targets(_bundle(repo_copy, ('pi',)))
    with pytest.raises(HubError, match='hub/rendered/claude'):
        _bundle(repo_copy, ('claude',))


# --- image build: Dockerfile and context -----------------------------------------------------------

def _dockerfile_stages():
    stages, current = [], None
    text = (ROOT / 'hub/Dockerfile').read_text(encoding='utf-8').replace('\\\n', ' ')
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        word, _, rest = line.partition(' ')
        if word.upper() == 'FROM':
            parts = rest.split()
            name = parts[parts.index('AS') + 1] if 'AS' in parts else None
            current = {'image': parts[0], 'name': name, 'steps': []}
            stages.append(current)
        elif current is not None:
            current['steps'].append((word.upper(), rest.strip()))
    return stages


def test_dockerfile_is_multi_stage_with_a_pinned_node_render_stage():
    import re
    stages = _dockerfile_stages()
    assert len(stages) == 2
    render, runtime = stages
    assert re.fullmatch(r'node:\d+\.\d+\.\d+-slim', render['image']), 'pin the node image to a full version'
    runs = ' '.join(rest for word, rest in render['steps'] if word == 'RUN')
    assert 'npm ci' in runs, 'the render stage must install from the lockfile'
    assert 'scripts/render-instructions.sh /render' in runs
    copied = ' '.join(rest for word, rest in render['steps'] if word == 'COPY')
    assert 'package-lock.json' in copied and '.rulesync/rules' in copied and 'rulesync.jsonc' in copied
    assert runtime['image'].startswith('python:') and 'node' not in runtime['image']


def test_runtime_stage_copies_the_render_and_has_no_node():
    runtime = _dockerfile_stages()[1]
    froms = [rest for word, rest in runtime['steps'] if word == 'COPY' and '--from=' in rest]
    assert froms == [f'--from={_dockerfile_stages()[0]["name"]} /render/ hub/rendered/']
    text = ' '.join(rest for _, rest in runtime['steps'])
    assert 'nodejs' not in text and 'npm' not in text
    assert all(not rest.startswith('--from') or 'render' in rest for word, rest in runtime['steps'] if word == 'COPY')


def test_dockerignore_lets_the_render_inputs_in_and_keeps_a_local_render_out():
    lines = (ROOT / 'hub/Dockerfile.dockerignore').read_text(encoding='utf-8').split('\n')
    rules = [line for line in lines if line and not line.startswith('#')]
    dotted = rules.index('**/.*')
    for needed in ('!package.json', '!package-lock.json', '!rulesync.jsonc', '!.rulesync/rules/'):
        assert needed in rules, needed
    assert rules.index('!.rulesync/rules/') > dotted, '.rulesync is a dotdir: re-include it after **/.*'
    assert 'hub/rendered/' in rules, 'a stale local render must never enter the image'
    assert rules.index('hub/rendered/') > rules.index('!hub/')
    assert not any(rule.startswith('!') and 'node_modules' in rule for rule in rules)


# --- KSTACK_HUB_OWNS_INSTRUCTIONS: the hub becomes the single writer --------

def _owns(tmp_path, *, env=None, env_file=None):
    """Exit status of hub_owns_instructions in a clean, temp-only environment."""
    xdg = tmp_path / 'xdg'
    (xdg / 'kstack').mkdir(parents=True, exist_ok=True)
    if env_file is not None:
        (xdg / 'kstack' / 'env').write_text(env_file)
    run_env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'XDG_CONFIG_HOME': str(xdg)}
    run_env.update(env or {})
    proc = subprocess.run(
        ['bash', '-c', '. scripts/lib/host-tools.sh; hub_owns_instructions'],
        cwd=ROOT, env=run_env, capture_output=True, text=True,
    )
    return proc.returncode


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
def test_hub_does_not_own_instructions_by_default(tmp_path):
    assert _owns(tmp_path) != 0


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
def test_hub_owns_instructions_from_env_or_env_file(tmp_path):
    assert _owns(tmp_path, env={'KSTACK_HUB_OWNS_INSTRUCTIONS': '1'}) == 0
    assert _owns(tmp_path, env_file='KSTACK_HUB_OWNS_INSTRUCTIONS=1\n') == 0


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
@pytest.mark.parametrize('value', ['0', '', 'yes', 'true'])
def test_only_the_literal_1_turns_ownership_on(tmp_path, value):
    assert _owns(tmp_path, env={'KSTACK_HUB_OWNS_INSTRUCTIONS': value}) != 0


@pytest.mark.parametrize('script,expected', [('agents-sync.sh', 3), ('agents-check.sh', 3)])
def test_every_rules_generate_is_guarded_by_the_flag(script, expected):
    lines = [
        line.strip()
        for line in (ROOT / 'scripts' / script).read_text().splitlines()
        if '--features rules' in line and not line.lstrip().startswith('#')
    ]
    assert len(lines) == expected
    for line in lines:
        assert line.startswith('hub_owns_instructions || '), line


def test_mcp_generation_is_not_guarded():
    for script in ('agents-sync.sh', 'agents-check.sh'):
        for line in (ROOT / 'scripts' / script).read_text().splitlines():
            if line.strip().startswith('mcp_generate'):
                assert 'hub_owns_instructions' not in line, line
