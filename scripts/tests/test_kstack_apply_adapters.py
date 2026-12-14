"""agy / pi / opencode hook adapters and the opencode agent carve-out of kstack-apply."""
import json
import os
import sys
from pathlib import Path

import pytest

import posix_marks

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import adapters, generated
from kstack_apply.core import Config
from kstack_apply.protocol import ProtocolError
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)


def entry(identity='hook-one', program='tool', args=None, **options):
    """A hook entry; unlike the shared helper, `event` can be overridden."""
    return {'id': identity, 'event': 'stop', 'program': program, 'args': args or [],
            'timeout_sec': 3, 'fail_open': True, **options}


def managed(harness, *entries, files=None):
    return {'files': files or [], 'symlinks': [], 'entries': {harness: list(entries)}}


def read(path):
    """UTF-8 text, never the locale codec (cp1252 on Windows mangles the generated files' em-dash)."""
    return path.read_text(encoding='utf-8')


def write(path, text):
    """Exact bytes: write_text would turn each LF into CRLF on Windows."""
    path.write_bytes(text.encode('utf-8'))


def backups(client):
    root = client.tmp / 'apply' / 'backups'
    return [path.read_bytes() for path in root.rglob('*') if path.is_file()] if root.exists() else []


# ---------------------------------------------------------------- agy merge units

def test_merge_agy_renders_empty_source_like_hooks_sync():
    text, ids = adapters.merge_agy('', [entry('a', args=['x y'])], set())
    assert ids == ['a']
    assert text == json.dumps({'a': {'Stop': [{'type': 'command', 'command': "tool 'x y'", 'timeout': 3}]}}, indent=2) + '\n'


def test_merge_agy_groups_tool_events_and_keeps_matcher():
    text, _ = adapters.merge_agy('{}', [entry('a', event='pre_tool_use', matcher='Bash')], set())
    handler = {'type': 'command', 'command': 'tool', 'timeout': 3}
    assert json.loads(text) == {'a': {'PreToolUse': [{'hooks': [handler], 'matcher': 'Bash'}]}}


def test_merge_agy_accepts_mapped_event_names():
    text, _ = adapters.merge_agy('', [entry('a', event='SessionStart')], set())
    assert list(json.loads(text)['a']) == ['SessionStart']


def test_merge_agy_is_lossless_for_user_entries_and_idempotent():
    source = '{\n    "user":  {"keep":   1},\n  "old": {"Stop": []},\n"a": {"Stop":[]}\n}\n'
    text, ids = adapters.merge_agy(source, [entry('a'), entry('b')], {'old', 'a'})
    assert ids == ['a', 'b']
    assert '"user":  {"keep":   1}' in text
    parsed = json.loads(text)
    assert 'old' not in parsed and set(parsed) == {'user', 'a', 'b'}
    again, _ = adapters.merge_agy(text, [entry('a'), entry('b')], {'a', 'b'})
    assert again == text


def test_merge_agy_removes_only_owned_ids():
    source = json.dumps({'user': {'Stop': []}, 'mine': {'Stop': []}}, indent=2) + '\n'
    text, ids = adapters.merge_agy(source, [], {'mine'})
    assert ids == [] and json.loads(text) == {'user': {'Stop': []}}


def test_merge_agy_windows_command_is_encoded():
    text, _ = adapters.merge_agy('', [entry('a')], set(), windows=True)
    assert '-EncodedCommand' in json.loads(text)['a']['Stop'][0]['command']


@pytest.mark.parametrize('source', ['[1]', '{"a": ', 'null'])
def test_merge_agy_rejects_non_object_or_broken_json(source):
    with pytest.raises(ProtocolError):
        adapters.merge_agy(source, [entry('a')], set())


# ---------------------------------------------------------------- generated files

def test_generated_marker_detection():
    assert generated.is_generated(generated.render_pi([]))
    assert generated.is_generated(generated.render_opencode([]).replace('\n', '\r\n'))
    assert not generated.is_generated('// my own extension\n')
    assert not generated.is_generated('')


def test_hook_list_uses_registry_event_names_and_milliseconds():
    hooks = adapters.generated_hooks([entry('a', args=['x y'], event='Stop')], windows=False)
    assert hooks == [{'id': 'a', 'event': 'stop', 'command': "tool 'x y'", 'timeoutMs': 3000}]


def test_hook_list_windows_command_is_encoded_and_json_safe():
    hooks = adapters.generated_hooks([entry('a', args=['x y'])], windows=True)
    assert '-EncodedCommand' in hooks[0]['command']
    assert '||' not in hooks[0]['command']
    assert json.loads(json.dumps(hooks)) == hooks


# ---------------------------------------------------------------- integration: agy

def test_agy_apply_merges_without_touching_user_entries(client):
    path = client.home / '.gemini/config/hooks.json'
    path.parent.mkdir(parents=True)
    write(path, '{\n  "user":   {"Stop": []}\n}\n')
    proc, result = client(managed=managed('agy', entry('hook-one')), bundle=archive([]))
    assert proc.returncode == 0, result
    text = read(path)
    assert '"user":   {"Stop": []}' in text and 'hook-one' in json.loads(text)
    proc, result = client(managed=managed('agy', entry('hook-one')), bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert read(path) == text
    proc, result = client(managed=managed('agy'), bundle=archive([]), generation=3)
    assert proc.returncode == 0, result
    assert json.loads(read(path)) == {'user': {'Stop': []}}


def test_agy_creates_missing_file(client):
    proc, result = client(managed=managed('agy', entry('hook-one')), bundle=archive([]))
    assert proc.returncode == 0, result
    assert 'hook-one' in json.loads(read(client.home / '.gemini/config/hooks.json'))


def test_agy_rollback_restores_previous_hooks(client):
    path = client.home / '.gemini/config/hooks.json'
    first = managed('agy', entry('hook-one'))
    proc, result = client(managed=first, bundle=archive([]))
    assert proc.returncode == 0, result
    before = read(path)
    proc, result = client(managed=managed('agy', entry('hook-two')), bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert set(json.loads(read(path))) == {'hook-two'}
    proc, result = client('rollback', managed=first, bundle=archive([]), generation=3)
    assert proc.returncode == 0, result
    assert read(path) == before


# ---------------------------------------------------------------- integration: pi / opencode

HARNESS_FILES = [('pi', '.pi/agent/extensions/hooks-registry.ts', generated.render_pi),
                 ('opencode', None, generated.render_opencode)]


def live_path(client, harness, relative):
    return client.home / relative if relative else Path(client.env['XDG_CONFIG_HOME']) / 'opencode/plugin/hooks-registry.js'


@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
def test_generated_file_is_written_and_idempotent(client, harness, relative, render):
    path = live_path(client, harness, relative)
    desired = managed(harness, entry('hook-one', args=['a']))
    proc, result = client(managed=desired, bundle=archive([]))
    assert proc.returncode == 0, result
    # The receiver wraps commands in an encoded PowerShell invocation on Windows; ask it for the expected value.
    expected = render(adapters.generated_hooks([entry('hook-one', args=['a'])], windows=os.name == 'nt'))
    assert read(path) == expected
    proc, result = client(managed=desired, bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert read(path) == expected


@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
def test_generated_file_refuses_to_overwrite_foreign_file(client, harness, relative, render):
    path = live_path(client, harness, relative)
    path.parent.mkdir(parents=True)
    write(path, '// hand written\n')
    proc, result = client(managed=managed(harness, entry('hook-one')), bundle=archive([]))
    assert proc.returncode != 0 and not result['ok']
    assert read(path) == '// hand written\n'


@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
def test_generated_file_adoption_keeps_a_backup(client, harness, relative, render):
    path = live_path(client, harness, relative)
    path.parent.mkdir(parents=True)
    write(path, '// hand written\n')
    proc, result = client(managed=managed(harness, entry('hook-one')), bundle=archive([]),
                          extra_env={'KSTACK_APPLY_ADOPT_GENERATED': '1'})
    assert proc.returncode == 0, result
    assert generated.is_generated(read(path))
    assert b'// hand written\n' in backups(client)


@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
def test_empty_entries_leave_foreign_file_and_missing_file_alone(client, harness, relative, render):
    path = live_path(client, harness, relative)
    proc, result = client(managed=managed(harness), bundle=archive([]))
    assert proc.returncode == 0, result
    assert not path.exists()
    path.parent.mkdir(parents=True)
    write(path, '// hand written\n')
    proc, result = client(managed=managed(harness), bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert read(path) == '// hand written\n'


@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
def test_removing_all_entries_empties_the_generated_hook_list(client, harness, relative, render):
    path = live_path(client, harness, relative)
    proc, result = client(managed=managed(harness, entry('hook-one')), bundle=archive([]))
    assert proc.returncode == 0, result
    proc, result = client(managed=managed(harness), bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert read(path) == render([])


@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
@pytest.mark.parametrize('drift', [False, True])
def test_generated_file_rollback_restores_previous_content(client, harness, relative, render, drift):
    path = live_path(client, harness, relative)
    first = managed(harness, entry('hook-one'))
    proc, result = client(managed=first, bundle=archive([]))
    assert proc.returncode == 0, result
    before = read(path)
    proc, result = client(managed=managed(harness, entry('hook-two')), bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert read(path) != before
    if drift:
        write(path, read(path) + '// local edit\n')
    proc, result = client('rollback', managed=first, bundle=archive([]), generation=3)
    assert proc.returncode == 0, result
    assert read(path) == before


@posix_marks.SYMLINKS
@pytest.mark.parametrize('harness, relative, render', HARNESS_FILES)
def test_generated_file_refuses_symlink(client, harness, relative, render):
    path = live_path(client, harness, relative)
    path.parent.mkdir(parents=True)
    outside = client.tmp / 'outside'
    write(outside, 'x')
    path.symlink_to(outside)
    proc, result = client(managed=managed(harness, entry('hook-one')), bundle=archive([]))
    assert proc.returncode != 0
    assert read(outside) == 'x'


def test_all_harnesses_in_one_apply(client):
    desired = {'files': [], 'symlinks': [], 'entries': {name: [entry('hook-one')] for name in ('claude', 'codex', 'agy', 'pi', 'opencode')}}
    proc, result = client(managed=desired, bundle=archive([]))
    assert proc.returncode == 0, result
    assert set(result['applied']['merged']) >= {'claude', 'codex', 'agy'}
    proc, result = client(managed=desired, bundle=archive([]), generation=2)
    assert proc.returncode == 0, result
    assert result['applied']['merged'] == []


# ---------------------------------------------------------------- preflight features

def test_preflight_advertises_features(client):
    proc, result = client('status')
    assert proc.returncode == 0, result
    assert {'hooks-v2', 'opencode-agents-v1'} <= set(result['preflight']['features'])


# ---------------------------------------------------------------- opencode agent carve-out

def agent_dir(client):
    return Path(client.env['XDG_CONFIG_HOME']) / 'opencode/agent'


def test_opencode_agent_file_is_written_under_config_home(client):
    files = [{'source': 'agent', 'target': str(agent_dir(client) / 'reviewer.md')}]
    proc, result = client(managed={'files': files, 'symlinks': [], 'entries': {}}, bundle=archive([('agent', 'file', b'# agent\n')]))
    assert proc.returncode == 0, result
    assert (agent_dir(client) / 'reviewer.md').read_bytes() == b'# agent\n'


def test_opencode_agent_relative_target_follows_xdg_config_home(client):
    files = [{'source': 'agent', 'target': '.config/opencode/agent/reviewer.md'}]
    proc, result = client(managed={'files': files, 'symlinks': [], 'entries': {}}, bundle=archive([('agent', 'file', b'# agent\n')]))
    assert proc.returncode == 0, result
    assert (agent_dir(client) / 'reviewer.md').read_bytes() == b'# agent\n'
    assert not (client.home / '.config').exists()


@pytest.fixture
def cfg(client):
    return Config(dict(client.env), windows=False)


@pytest.mark.parametrize('raw', ['opencode/agent/x.md', 'opencode/agent/X.MD', 'opencode/agent/a b.md'])
def test_target_accepts_direct_markdown_children(cfg, raw):
    assert cfg.target(str(cfg.config_home / raw)) == cfg.config_home / raw


@pytest.mark.parametrize('raw', [
    'opencode/agent/nested/x.md', 'opencode/agent/x.txt', 'opencode/agent/.md', 'opencode/agent', 'opencode/agent/',
    'opencode/plugin/x.md', 'opencode/x.md', 'opencode/agent/../plugin/x.md', 'opencode/agents/x.md',
    'opencode/agent/hooks-registry.js', 'opencode',
])
def test_target_rejects_everything_else_under_opencode(cfg, raw):
    with pytest.raises(ProtocolError):
        cfg.target(str(cfg.config_home / raw))


def test_target_still_rejects_other_opencode_paths_with_default_config_home(tmp_path):
    home = tmp_path / 'h'
    home.mkdir()
    cfg = Config({'HOME': str(home), 'KSTACK_HOST_ID': 'h'}, windows=False)
    assert cfg.target('.config/opencode/agent/x.md') == home / '.config/opencode/agent/x.md'
    with pytest.raises(ProtocolError):
        cfg.target('.config/opencode/plugin/x.md')


def test_target_windows_compares_agent_dir_case_insensitively(tmp_path):
    cfg = Config({'HOME': str(tmp_path), 'XDG_CONFIG_HOME': str(tmp_path / 'cfg')}, windows=True)
    # The suffix test is case-folded; the directory comparison goes through path_key.
    assert cfg.target(str(tmp_path / 'cfg/opencode/agent/X.MD')).name == 'X.MD'
    with pytest.raises(ProtocolError):
        cfg.target(str(tmp_path / 'cfg/opencode/agent/sub/x.md'))


def test_target_carve_out_under_windows_rules(tmp_path):
    home = tmp_path / 'h'
    home.mkdir()
    cfg = Config({'HOME': str(home), 'KSTACK_HOST_ID': 'h'}, windows=True)
    agent = cfg.config_home / 'opencode/agent'
    assert cfg.target(str(agent / 'X.MD')) == agent / 'X.MD'
    for raw in ('opencode/agent/sub/x.md', 'opencode/agent/x.md.', 'opencode/agent/x:y.md', 'opencode/plugin/x.md'):
        with pytest.raises(ProtocolError):
            cfg.target(str(cfg.config_home / raw))
