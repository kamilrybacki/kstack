"""End-to-end and unit tests for the hub-owned MCP server writers (receiver side). Fixtures only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from kstack_apply import mcp_apply, mcp_toml  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402
from test_kstack_apply_integration import archive, client  # noqa: E402,F401  (client is a fixture)


def item(name, spec=None, **extra):
    return {'name': name, 'spec': spec if spec is not None else {'command': 'tool-' + name, 'args': ['serve']}, **extra}


def managed(mcp=None):
    value = {'files': [], 'entries': {}, 'symlinks': []}
    if mcp is not None:
        value['mcp'] = mcp
    return value


def paths(client):
    home, config = client.home, client.tmp / 'config'
    return {'claude': home / '.claude.json', 'codex': home / '.codex/config.toml',
            'agy': home / '.gemini/config/mcp_config.json', 'opencode': config / 'opencode/opencode.jsonc'}


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())


def apply(client, mcp, generation, **kwargs):
    kwargs.setdefault('bundle', archive([]))
    return client(generation=generation, managed=managed(mcp), **kwargs)


def all_harness(items):
    return {name: items for name in ('claude', 'codex', 'opencode', 'agy')}


# --- gating / validation -------------------------------------------------------------

def test_preflight_advertises_mcp_v1(client):
    proc, result = client('status')
    assert proc.returncode == 0 and 'mcp-v1' in result['preflight']['features']


@pytest.mark.parametrize('bad', [
    [], {'unknown': []}, {'claude': {}}, {'claude': [{'name': 'x'}]}, {'claude': [item('a/b')]},
    {'claude': [item('a'), item('a')]}, {'claude': [item('a', {'command': '${SECRET}'})]},
    {'claude': [item('a', {'n': 1.5})]},
])
def test_invalid_mcp_section_is_rejected_before_writes(client, bad):
    proc, result = apply(client, bad, 1)
    assert proc.returncode != 0 and not result['ok']
    assert not any(path.exists() for path in paths(client).values())


def test_mcp_absent_touches_nothing(client):
    put(paths(client)['claude'], '{"mcpServers": {"mine": {"command": "x"}}}')
    proc, result = apply(client, None, 1)
    assert proc.returncode == 0, result
    assert json.loads(paths(client)['claude'].read_text()) == {'mcpServers': {'mine': {'command': 'x'}}}


# --- writing ------------------------------------------------------------------------------

def test_creates_missing_files_with_only_owned_key(client):
    proc, result = apply(client, all_harness([item('graft')]), 1)
    assert proc.returncode == 0, result
    found = paths(client)
    assert json.loads(found['claude'].read_text()) == {'mcpServers': {'graft': {'command': 'tool-graft', 'args': ['serve']}}}
    assert json.loads(found['agy'].read_text()) == {'mcpServers': {'graft': {'command': 'tool-graft', 'args': ['serve']}}}
    assert 'graft' in found['opencode'].read_text()
    assert '[mcp_servers.graft]' in found['codex'].read_text()
    if sys.platform != 'win32':
        assert found['claude'].stat().st_mode & 0o777 == 0o600


def test_second_apply_is_a_noop_and_preserves_bytes(client):
    apply(client, all_harness([item('graft')]), 1)
    before = {key: path.read_bytes() for key, path in paths(client).items()}
    proc, result = apply(client, all_harness([item('graft')]), 2)
    assert proc.returncode == 0, result
    assert {key: path.read_bytes() for key, path in paths(client).items()} == before


def test_unowned_members_comments_and_crlf_are_preserved(client):
    found = paths(client)
    put(found['claude'], '{\r\n  "theme": "dark",\r\n  "mcpServers": {\r\n    "mine": {"command": "x"}\r\n  }\r\n}\r\n')
    put(found['opencode'], '// keep me\r\n{\r\n  "model": "m", // note\r\n  "mcp": {}\r\n}\r\n')
    put(found['codex'], '# header\r\nmodel = "m"\r\n\r\n[mcp_servers.mine]\r\ncommand = "x"\r\n')
    proc, result = apply(client, all_harness([item('graft')]), 1)
    assert proc.returncode == 0, result
    claude = found['claude'].read_bytes()
    assert b'"theme": "dark"' in claude and b'"mine"' in claude and b'\n' not in claude.replace(b'\r\n', b'')
    assert json.loads(claude)['mcpServers']['graft']['command'] == 'tool-graft'
    opencode = found['opencode'].read_bytes()
    assert b'// keep me' in opencode and b'// note' in opencode and b'\n' not in opencode.replace(b'\r\n', b'')
    codex = found['codex'].read_bytes()
    assert codex.startswith(b'# header\r\nmodel = "m"') and b'[mcp_servers.mine]' in codex
    assert b'\n' not in codex.replace(b'\r\n', b'')


def test_adopt_unowned_then_remove_when_no_longer_desired(client):
    found = paths(client)
    put(found['claude'], json.dumps({'mcpServers': {'graft': {'command': 'old'}, 'mine': {'command': 'x'}}}))
    apply(client, {'claude': [item('graft')]}, 1)
    servers = json.loads(found['claude'].read_text())['mcpServers']
    assert servers['graft']['command'] == 'tool-graft' and servers['mine'] == {'command': 'x'}
    apply(client, {'claude': []}, 2)
    assert json.loads(found['claude'].read_text()) == {'mcpServers': {'mine': {'command': 'x'}}}


def test_unowned_server_not_desired_is_never_touched(client):
    found = paths(client)
    text = '{"mcpServers": {"mine": {"command": "x"}}}'
    put(found['claude'], text)
    apply(client, {'claude': [item('other')]}, 1)
    apply(client, {'claude': []}, 2)
    assert json.loads(found['claude'].read_text()) == {'mcpServers': {'mine': {'command': 'x'}}}


def test_harness_missing_from_section_removes_its_owned_servers(client):
    found = paths(client)
    apply(client, all_harness([item('graft')]), 1)
    apply(client, {'claude': [item('graft')]}, 2)
    assert 'graft' not in found['codex'].read_text() and 'graft' not in json.loads(found['agy'].read_text())['mcpServers']
    assert 'graft' in found['claude'].read_text()


def test_requires_unset_variable_omits_the_server(client):
    found = paths(client)
    apply(client, {'claude': [item('herdr', requires=['KSTACK_HERDR_MCP_JS']), item('graft')]}, 1)
    assert list(json.loads(found['claude'].read_text())['mcpServers']) == ['graft']
    proc, result = apply(client, {'claude': [item('herdr', {'command': '${KSTACK_HERDR_MCP_JS}'}, requires=['KSTACK_HERDR_MCP_JS'])]},
                         2, extra_env={'KSTACK_HERDR_MCP_JS': '/opt/herdr/mcp.js'})
    assert proc.returncode == 0, result
    assert json.loads(found['claude'].read_text())['mcpServers'] == {'herdr': {'command': '/opt/herdr/mcp.js'}}


@pytest.mark.parametrize('harness,text', [('claude', '{bad'), ('agy', '[1]'), ('opencode', '{"mcp": []}'),
                                            ('claude', '{"mcpServers": []}'), ('codex', 'key = """\nx\n"""\n')])
def test_malformed_config_fails_the_plan_before_any_write(client, harness, text):
    found = paths(client)
    put(found[harness], text)
    mcp = {'claude': [item('graft')], harness: [item('graft')]}
    proc, result = apply(client, mcp, 1)
    assert proc.returncode != 0 and not result['ok']
    assert found[harness].read_text() == text
    if harness != 'claude':
        assert not found['claude'].exists()


def test_symlinked_config_is_refused(client):
    if sys.platform == 'win32':
        pytest.skip('symlinks need privileges on windows')
    found = paths(client)
    real = client.tmp / 'real.json'
    real.write_text('{}')
    found['claude'].symlink_to(real)
    proc, result = apply(client, {'claude': [item('graft')]}, 1)
    assert proc.returncode != 0 and real.read_text() == '{}'


@pytest.mark.parametrize('harness', ['claude', 'opencode', 'codex', 'agy'])
def test_files_mapping_cannot_target_mcp_configs(client, harness):
    bundle = archive([('payload', 'file', b'x')])
    desired = {'files': [{'source': 'payload', 'target': str(paths(client)[harness])}], 'entries': {}, 'symlinks': []}
    proc, result = client(bundle=bundle, managed=desired, generation=1)
    assert proc.returncode != 0 and not result['ok']
    assert 'invalid tar' not in json.dumps(result) and not paths(client)[harness].exists()


# --- rollback / recover ---------------------------------------------------------------------

def test_rollback_restores_prior_state_and_keeps_concurrent_edits(client):
    found = paths(client)
    put(found['claude'], json.dumps({'theme': 'dark', 'mcpServers': {'graft': {'command': 'old'}}}))
    first = managed({'claude': [item('graft', {'command': 'v1'})]})
    second = managed({'claude': [item('graft', {'command': 'v2'}), item('extra')]})
    assert client(generation=1, managed=first, bundle=archive([]))[0].returncode == 0
    assert client(generation=2, managed=second, bundle=archive([]))[0].returncode == 0
    data = json.loads(found['claude'].read_text())
    data['theme'] = 'light'  # live writer changes an unowned key after the last apply
    found['claude'].write_text(json.dumps(data))
    proc, result = client('rollback', generation=3, managed=first, bundle=archive([]))
    assert proc.returncode == 0, result
    data = json.loads(found['claude'].read_text())
    assert data['theme'] == 'light'
    assert data['mcpServers'] == {'graft': {'command': 'v1'}}


def test_recover_re_merges_owned_servers_only(client):
    found = paths(client)
    put(found['claude'], json.dumps({'mcpServers': {'graft': {'command': 'old'}}}))
    assert apply(client, {'claude': [item('graft'), item('extra')]}, 1)[0].returncode == 0
    data = json.loads(found['claude'].read_text())
    data['theme'] = 'light'
    found['claude'].write_text(json.dumps(data))
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert json.loads(found['claude'].read_text()) == {'theme': 'light', 'mcpServers': {'graft': {'command': 'old'}}}


def test_recover_of_first_apply_deletes_created_toml_and_empties_json(client):
    found = paths(client)
    assert apply(client, {'claude': [item('graft')], 'codex': [item('graft')]}, 1)[0].returncode == 0
    proc, result = client('recover', unsigned=True)
    assert proc.returncode == 0, result
    assert not found['codex'].exists()
    assert json.loads(found['claude'].read_text()) == {'mcpServers': {}}


# --- drift -------------------------------------------------------------------------------------

def test_status_reports_mcp_changed_and_missing(client):
    found = paths(client)
    assert apply(client, {'claude': [item('graft'), item('other')], 'codex': [item('graft')]}, 1)[0].returncode == 0
    proc, result = client('status')
    assert result['mcp_changed'] == [] and result['mcp_missing'] == [] and result['drift'] == []
    data = json.loads(found['claude'].read_text())
    data['mcpServers']['graft']['command'] = 'edited'
    del data['mcpServers']['other']
    found['claude'].write_text(json.dumps(data))
    found['codex'].write_text(found['codex'].read_text().replace('tool-graft', 'edited'))
    proc, result = client('status')
    assert result['mcp_changed'] == ['claude:graft', 'codex:graft']
    assert result['mcp_missing'] == ['claude:other']
    assert str(found['claude']) in result['drift'] and str(found['codex']) in result['drift']


def test_drift_re_resolves_against_the_current_environment(client):
    spec = {'command': '${KSTACK_HERDR_MCP_JS}'}
    mcp = {'claude': [item('herdr', spec, requires=['KSTACK_HERDR_MCP_JS'])]}
    assert apply(client, mcp, 1, extra_env={'KSTACK_HERDR_MCP_JS': '/opt/a.js'})[0].returncode == 0
    proc, result = client('status', extra_env={'KSTACK_HERDR_MCP_JS': '/opt/a.js'})
    assert result['mcp_changed'] == []
    proc, result = client('status', extra_env={'KSTACK_HERDR_MCP_JS': '/opt/b.js'})
    assert result['mcp_changed'] == ['claude:herdr']
    proc, result = client('status')  # variable unset: the server resolves to nothing, so it is not "missing"
    assert result['mcp_missing'] == []


# --- concurrency (in-process) ----------------------------------------------------------------

def test_write_with_remerges_once_when_the_file_changes_underneath(tmp_path, monkeypatch):
    target = tmp_path / 'c.json'
    target.write_text('{"mcpServers": {}}')
    real, calls = mcp_apply._digest, []

    def racing(path):
        calls.append(1)
        if len(calls) == 2:  # the pre-rename re-hash of the first attempt: a live writer lands a change
            target.write_text('{"theme": "light", "mcpServers": {}}')
        return real(path)

    monkeypatch.setattr(mcp_apply, '_digest', racing)
    mcp_apply.write_with(target, lambda text: mcp_apply.merge_text('claude', text, {'graft': {'command': 'x'}}, set()))
    assert json.loads(target.read_text()) == {'theme': 'light', 'mcpServers': {'graft': {'command': 'x'}}}


def test_write_with_fails_when_the_file_keeps_changing(tmp_path, monkeypatch):
    target = tmp_path / 'c.json'
    target.write_text('{}')
    counter = iter(range(100))
    monkeypatch.setattr(mcp_apply, '_digest', lambda path: str(next(counter)))
    with pytest.raises(ProtocolError, match='changed while being written'):
        mcp_apply.write_with(target, lambda text: mcp_apply.merge_text('claude', text, {'a': {'command': 'x'}}, set()))
    assert target.read_text() == '{}'


def test_write_with_preserves_file_mode(tmp_path):
    if sys.platform == 'win32':
        pytest.skip('posix modes')
    target = tmp_path / 'c.json'
    target.write_text('{}')
    target.chmod(0o640)
    mcp_apply.write_with(target, lambda text: mcp_apply.merge_text('claude', text, {'a': {'command': 'x'}}, set()))
    assert target.stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize('harness,before,names', [
    ('claude', '{"mcpServers": {"a": {"command": "old"}}}', ['a', 'b']),
    ('opencode', '{"mcp": {"a": {"command": "old"}}}', ['a', 'b']),
    ('codex', '[mcp_servers.a]\ncommand = "old"\n', ['a', 'b']),
])
def test_restore_text_puts_back_before_state_for_owned_names_only(harness, before, names):
    current = mcp_apply.merge_text(harness, before, {'a': {'command': 'new'}, 'b': {'command': 'added'}}, set())
    current = mcp_apply.merge_text(harness, current, {'c': {'command': 'live'}}, set())
    restored = mcp_apply.restore_text(harness, current, before, names)
    assert 'live' in restored and 'added' not in restored and 'new' not in restored and 'old' in restored


def test_toml_server_blocks_and_restore_roundtrip():
    source = '# c\nmodel = "m"\n\n[mcp_servers.a]\ncommand = "x"\nargs = ["1"]\n\n[mcp_servers.b]\ncommand = "y"\n'
    blocks = mcp_toml.server_blocks(source)
    assert set(blocks) == {'a', 'b'} and blocks['a'].startswith('[mcp_servers.a]')
    removed = mcp_toml.edit_servers(source, {}, {'a'})
    assert '[mcp_servers.a]' not in removed
    assert mcp_toml.restore_servers(removed, {'a': blocks['a']}, set()).count('[mcp_servers.a]') == 1
    with pytest.raises(ProtocolError):
        mcp_toml.restore_servers(source, {'../x': '[mcp_servers.x]\n'}, set())
    with pytest.raises(ProtocolError):
        mcp_toml.restore_servers(source, {'a': 'model = "evil"\n'}, set())


def test_plan_op_reports_without_writing_mcp_configs(client):
    proc, result = client('plan', managed=managed(all_harness([item('graft')])), bundle=archive([]))
    assert proc.returncode == 0, result
    assert not any(path.exists() for path in paths(client).values())
