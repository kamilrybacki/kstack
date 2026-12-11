"""Round-trip tests for scripts/plugins-capture.py on a fixture HOME (never the real one)."""
import json
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

from kstack_apply import plugins  # noqa: E402

SHA = 'c' * 40
FAKE_HOME = '/home/example'
SECRET = 'sk-example-not-a-real-secret'


def _load():
    loader = SourceFileLoader('plugins_capture', str(ROOT / 'scripts' / 'plugins-capture.py'))
    module = module_from_spec(spec_from_loader('plugins_capture', loader))
    loader.exec_module(module)
    return module


capture = _load()


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')


def _install(version, sha=SHA, scope='user'):
    return {'scope': scope, 'installPath': f'{FAKE_HOME}/.claude/plugins/cache/x/{version}',
            'version': version, 'gitCommitSha': sha, 'installedAt': '2026-01-01T00:00:00Z'}


@pytest.fixture
def home(tmp_path):
    root = tmp_path / 'home'
    claude = root / '.claude'
    _write(claude / 'plugins/installed_plugins.json', {'version': 2, 'plugins': {
        'alpha@example-market': [_install('1.2.3')],
        'beta@example-market': [_install('0.1.0', sha='')],
        'gamma@example-market': [_install('2.0.0', scope='project'), _install('2.0.1')],
        'proj-only@example-market': [_install('3.0.0', scope='project')],
        'foreign@local-market': [_install('1.0.0')],
    }})
    _write(claude / 'plugins/known_marketplaces.json', {
        'example-market': {'source': {'source': 'github', 'repo': 'example/market'},
                           'installLocation': f'{FAKE_HOME}/.claude/plugins/marketplaces/example-market',
                           'lastUpdated': '2026-01-01T00:00:00Z'},
        'other-market': {'source': {'source': 'github', 'repo': 'example/other'}, 'installLocation': FAKE_HOME},
        'local-market': {'source': {'source': 'directory', 'path': f'{FAKE_HOME}/local'}},
    })
    _write(claude / 'settings.json', {
        'enabledPlugins': {'alpha@example-market': True, 'beta@example-market': False,
                           'gamma@example-market': True},
        'env': {'API_TOKEN': SECRET}, 'model': 'x'})
    _write(root / '.claude.json', {'oauthAccount': SECRET})
    _write(root / '.codex/config.toml',
           f'model = "x"\ntoken = "{SECRET}"\n[plugins."cx-one@openai-curated"]\nenabled = true\n'
           '[plugins."cx-off@openai-curated"]\nenabled = false\n')
    return root


def test_round_trip_validates_and_matches_the_fixture(home):
    manifest, warnings = capture.capture(home, npm={})
    assert manifest == {
        'version': 1,
        'claude': {
            'marketplaces': {'example-market': {'repo': 'example/market'},
                             'other-market': {'repo': 'example/other'}},
            'plugins': {'alpha@example-market': {'enabled': True, 'version': '1.2.3', 'sha': SHA},
                        'beta@example-market': {'enabled': False, 'version': '0.1.0', 'sha': ''},
                        'gamma@example-market': {'enabled': True, 'version': '2.0.1', 'sha': SHA}},
        },
        'codex': {'marketplaces': {'openai-curated': {'implicit': True}},
                  'plugins': {'cx-one@openai-curated': {'enabled': True}}},
    }
    assert plugins.check_plugins({'manifest': manifest, 'execute': False})['manifest'] == manifest
    assert any('local-market' in warning for warning in warnings)


def test_manifest_never_carries_paths_or_secrets(home):
    manifest, _ = capture.capture(home, npm={})
    text = json.dumps(manifest)
    for forbidden in ('installPath', FAKE_HOME, str(home), SECRET, 'installLocation', 'installedAt'):
        assert forbidden not in text


def test_only_user_scope_installs_are_captured(home):
    manifest, _ = capture.capture(home, npm={})
    assert 'proj-only@example-market' not in manifest['claude']['plugins']
    assert manifest['claude']['plugins']['gamma@example-market']['version'] == '2.0.1'


def test_non_github_marketplaces_and_their_plugins_are_skipped_with_a_warning(home):
    manifest, warnings = capture.capture(home, npm={})
    assert 'local-market' not in manifest['claude']['marketplaces']
    assert 'foreign@local-market' not in manifest['claude']['plugins']
    assert any('foreign@local-market' in warning for warning in warnings)


def test_enabled_state_comes_from_settings(home):
    settings = home / '.claude/settings.json'
    _write(settings, {'enabledPlugins': {'alpha@example-market': False}})
    manifest, _ = capture.capture(home, npm={})
    plugin_map = manifest['claude']['plugins']
    assert plugin_map['alpha@example-market']['enabled'] is False
    assert plugin_map['gamma@example-market']['enabled'] is False


def test_extra_known_marketplaces_in_settings_fill_gaps(home):
    _write(home / '.claude/settings.json', {'extraKnownMarketplaces': {
        'extra-market': {'source': {'source': 'github', 'repo': 'example/extra'}}}})
    manifest, _ = capture.capture(home, npm={})
    assert manifest['claude']['marketplaces']['extra-market'] == {'repo': 'example/extra'}


def test_codex_section_is_omitted_without_a_config(home):
    (home / '.codex/config.toml').unlink()
    manifest, _ = capture.capture(home, npm={})
    assert 'codex' not in manifest


def test_codex_with_nothing_enabled_is_an_explicit_empty_section(home):
    _write(home / '.codex/config.toml', '[plugins."cx-off@openai-curated"]\nenabled = false\n')
    manifest, _ = capture.capture(home, npm={})
    assert manifest['codex'] == {'marketplaces': {'openai-curated': {'implicit': True}}, 'plugins': {}}


def test_codex_plugin_from_an_unknown_marketplace_is_skipped(home):
    _write(home / '.codex/config.toml', '[plugins."cx@private-market"]\nenabled = true\n')
    manifest, warnings = capture.capture(home, npm={})
    assert manifest['codex']['plugins'] == {}
    assert any('cx@private-market' in warning for warning in warnings)


def test_missing_home_yields_a_bare_manifest(tmp_path):
    manifest, _ = capture.capture(tmp_path / 'nothing', npm={})
    assert manifest == {'version': 1, 'claude': {'marketplaces': {}, 'plugins': {}}}


def test_invalid_version_is_an_error_not_a_silent_drop(home):
    _write(home / '.claude/plugins/installed_plugins.json', {'plugins': {
        'alpha@example-market': [_install('not a version')]}})
    with pytest.raises(capture.CaptureError):
        capture.capture(home, npm={})


def test_npm_pins_are_parsed_and_validated():
    assert capture.parse_npm(['optimaizr@0.10.1']) == {'optimaizr': {'version': '0.10.1', 'bin': ['optimaizr']}}
    assert capture.parse_npm(['pkg@1.0.0:a,b']) == {'pkg': {'version': '1.0.0', 'bin': ['a', 'b']}}
    for bad in ('optimaizr', 'optimaizr@latest', '@1.0.0', 'a b@1.0.0', 'pkg@1.0.0;rm'):
        with pytest.raises(capture.CaptureError):
            capture.parse_npm([bad])


def test_main_writes_deterministic_json_and_keeps_existing_npm_pins(home, tmp_path):
    out = tmp_path / 'out' / 'manifest.json'
    _write(out, {'version': 1, 'npm': {'optimaizr': {'version': '0.10.1', 'bin': ['optimaizr']}}})
    assert capture.main(['--home', str(home), '--output', str(out)]) == 0
    first = out.read_text(encoding='utf-8')
    assert capture.main(['--home', str(home), '--output', str(out)]) == 0
    assert out.read_text(encoding='utf-8') == first
    written = json.loads(first)
    assert written['npm'] == {'optimaizr': {'version': '0.10.1', 'bin': ['optimaizr']}}
    assert first.endswith('\n') and list(written) == sorted(written)
    plugins.check_plugins({'manifest': written, 'execute': False})


def test_main_prints_to_stdout_without_output(home, capsys):
    assert capture.main(['--home', str(home), '--npm', 'optimaizr@0.10.1']) == 0
    written = json.loads(capsys.readouterr().out)
    assert written['npm']['optimaizr']['version'] == '0.10.1'


def test_main_reports_errors_with_a_nonzero_exit(home, capsys):
    assert capture.main(['--home', str(home), '--npm', 'bad']) == 1
    assert capsys.readouterr().err


def test_the_committed_manifest_is_valid_and_site_free():
    path = ROOT / 'plugins/manifest.json'
    text = path.read_text(encoding='utf-8')
    manifest = json.loads(text)
    plugins.check_plugins({'manifest': manifest, 'execute': True})
    for forbidden in ('installPath', '/home/', 'C:\\', 'installLocation'):
        assert forbidden not in text
    assert manifest['npm']['optimaizr']['version'] == '0.10.1'
    assert 'optimaizr@optimaizr' in manifest['claude']['plugins']
    assert text.endswith('\n')


def test_unmanaged_marketplaces_are_kept_and_their_plugins_not_captured(home):
    _write(home / '.codex/config.toml', '[plugins."cx-one@openai-curated"]\nenabled = true\n'
           '[plugins."browser@vendor-bundled"]\nenabled = true\n')
    unmanaged = {'claude': ['example-market'], 'codex': ['vendor-bundled']}
    manifest, _ = capture.capture(home, npm={}, unmanaged=unmanaged)
    assert manifest['claude']['marketplaces'] == {'example-market': {'unmanaged': True},
                                                  'other-market': {'repo': 'example/other'}}
    assert manifest['claude']['plugins'] == {}
    assert manifest['codex']['marketplaces'] == {'openai-curated': {'implicit': True},
                                                 'vendor-bundled': {'unmanaged': True}}
    assert manifest['codex']['plugins'] == {'cx-one@openai-curated': {'enabled': True}}


def test_main_keeps_existing_unmanaged_marketplaces(home, tmp_path):
    out = tmp_path / 'manifest.json'
    _write(out, {'version': 1, 'codex': {'marketplaces': {'vendor-bundled': {'unmanaged': True}}, 'plugins': {}}})
    assert capture.main(['--home', str(home), '--output', str(out)]) == 0
    written = json.loads(out.read_text(encoding='utf-8'))
    assert written['codex']['marketplaces']['vendor-bundled'] == {'unmanaged': True}
