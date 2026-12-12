"""Unit tests for the receiver's plugin validators, plan diff, runner and state."""
import copy
import os
import stat
import sys
import textwrap
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_apply import plugins  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

SHA = 'a' * 40
SHA2 = 'b' * 40

MANIFEST = {
    'version': 1,
    'claude': {
        'marketplaces': {'example-market': {'repo': 'example/market'}},
        'plugins': {
            'alpha@example-market': {'enabled': True, 'version': '1.2.3', 'sha': SHA},
            'beta@example-market': {'enabled': False, 'version': '0.1.0', 'sha': ''},
        },
    },
    'codex': {
        'marketplaces': {'openai-curated': {'implicit': True}},
        'plugins': {'gamma@openai-curated': {'enabled': True}},
    },
    'npm': {'optimaizr': {'version': '0.10.1', 'bin': ['optimaizr']}},
}


def desired(manifest=None, execute=True):
    return plugins.check_plugins({'manifest': copy.deepcopy(manifest or MANIFEST), 'execute': execute})


def empty_live(cli=True):
    return {
        'claude': {'cli': cli, 'marketplaces': {}, 'plugins': {}},
        'codex': {'cli': cli, 'marketplaces': {}, 'plugins': {}},
        'npm': {'available': cli, 'installed': {}},
    }


def matching_live():
    return {
        'claude': {
            'cli': True,
            'marketplaces': {'example-market': {'repo': 'example/market'}},
            'plugins': {
                'alpha@example-market': {'enabled': True, 'version': '1.2.3', 'sha': SHA},
                'beta@example-market': {'enabled': False, 'version': '0.1.0', 'sha': ''},
            },
        },
        'codex': {'cli': True, 'marketplaces': {}, 'plugins': {'gamma@openai-curated': {'enabled': True}}},
        'npm': {'available': True, 'installed': {'optimaizr': '0.10.1'}},
    }


def argvs(plan):
    return [step['argv'] for step in plan['steps']]


# --- validators -----------------------------------------------------------------------------

BAD = ['a%b', 'a^b', 'a&b', 'a|b', 'a<b', 'a>b', 'a"b', "a'b", 'a b', 'a\tb', 'a\nb', '', '-x', '../x', 'a;b', 'a$b', 'a`b']


@pytest.mark.parametrize('bad', BAD)
def test_validators_reject_shell_metacharacters_and_whitespace(bad):
    for check in (plugins.valid_plugin_id, plugins.valid_repo, plugins.valid_name):
        assert not check(bad)
    assert not plugins.valid_plugin_id(bad + '@market')
    assert not plugins.valid_plugin_id('plugin@' + bad)
    assert not plugins.valid_repo('owner/' + bad)
    assert not plugins.valid_semver(bad)
    assert not plugins.valid_sha(bad)


@pytest.mark.parametrize('bad', ['--flag/repo', '-x/repo', '-/repo', '--/x', 'owner/-x', 'owner/.x', 'owner/../x', 'a/b/c'])
def test_repo_rejects_leading_dash_owner_and_option_lookalikes(bad):
    assert not plugins.valid_repo(bad)


def test_every_validated_token_is_anchored_on_an_alphanumeric():
    """No token that reaches an argv may start with '-' (it would parse as an option)."""
    assert not plugins.valid_name('-pkg')
    assert not plugins.valid_plugin_id('-p@market')
    assert not plugins.valid_plugin_id('p@-market')
    assert not plugins.valid_semver('-1.0.0')
    assert not plugins.valid_plugin_version('-abcdef1')
    assert not plugins.valid_sha('-' + SHA[1:])
    assert plugins.valid_repo('0wner/repo')


def test_validators_accept_expected_shapes():
    assert plugins.valid_plugin_id('rust-analyzer-lsp@claude-plugins-official')
    assert plugins.valid_plugin_id('a.b_c@m-1')
    assert plugins.valid_repo('example/market.git-x')
    assert plugins.valid_semver('0.10.1')
    assert plugins.valid_semver('1.0.0-rc.1')
    assert not plugins.valid_semver('1.0')
    assert not plugins.valid_semver('^1.0.0')
    assert not plugins.valid_semver('latest')
    assert plugins.valid_sha(SHA)
    assert not plugins.valid_sha('xyz')
    assert plugins.valid_name('optimaizr')
    assert not plugins.valid_name('@scope/pkg')


def test_check_plugins_accepts_manifest_and_defaults():
    value = desired()
    assert value['execute'] is True
    assert value['manifest']['claude']['plugins']['alpha@example-market']['version'] == '1.2.3'


@pytest.mark.parametrize('mutate', [
    lambda m: m['claude']['plugins'].update({'bad id@example-market': {'enabled': True, 'version': '1.0.0', 'sha': ''}}),
    lambda m: m['claude']['plugins'].update({'x@unknown-market': {'enabled': True, 'version': '1.0.0', 'sha': ''}}),
    lambda m: m['claude']['marketplaces'].update({'m': {'repo': 'no spaces/allowed here'}}),
    lambda m: m['claude']['plugins']['alpha@example-market'].update({'version': '^1.2.3'}),
    lambda m: m['claude']['plugins']['alpha@example-market'].update({'sha': 'nothex'}),
    lambda m: m['claude']['plugins']['alpha@example-market'].update({'enabled': 'yes'}),
    lambda m: m['npm']['optimaizr'].update({'version': 'latest'}),
    lambda m: m['npm'].update({'bad&name': {'version': '1.0.0', 'bin': []}}),
    lambda m: m['npm']['optimaizr'].update({'bin': ['a|b']}),
    lambda m: m['codex']['plugins'].update({'x@unknown-market': {'enabled': True}}),
    lambda m: m.update({'version': 2}),
    lambda m: m.update({'extra': {}}),
    lambda m: m['claude']['plugins']['alpha@example-market'].update({'installPath': '/home/example/x'}),
])
def test_check_plugins_rejects_invalid_manifests(mutate):
    manifest = copy.deepcopy(MANIFEST)
    mutate(manifest)
    with pytest.raises(ProtocolError):
        plugins.check_plugins({'manifest': manifest, 'execute': True})


def test_check_plugins_rejects_bad_envelope():
    for value in (None, [], {'manifest': MANIFEST}, {'manifest': MANIFEST, 'execute': 1},
                  {'manifest': MANIFEST, 'execute': True, 'x': 1}, {'manifest': [], 'execute': True}):
        with pytest.raises(ProtocolError):
            plugins.check_plugins(value)


def test_npm_prefix_per_platform():
    assert plugins.npm_prefix('/home/example', windows=False, environ={}) == '/home/example/.local'
    assert plugins.npm_prefix('C:\\Users\\example', windows=True,
                              environ={'APPDATA': 'C:\\Users\\example\\AppData\\Roaming'}) \
        == 'C:\\Users\\example\\AppData\\Roaming\\npm'


@pytest.mark.parametrize('appdata', ['C:\\a%b', 'C:\\a^b', 'C:\\a&b', 'C:\\a|b', 'C:\\a<b', 'C:\\a>b', 'C:\\a"b', 'rel\\x', ''])
def test_npm_prefix_windows_rejects_unsafe_appdata(appdata):
    with pytest.raises(ProtocolError):
        plugins.npm_prefix('C:\\Users\\example', windows=True, environ={'APPDATA': appdata})


# --- plan diff ------------------------------------------------------------------------------

def test_plan_against_empty_home_is_ordered():
    plan = plugins.build_plan(desired(), empty_live(), {}, prefix='/home/example/.local')
    assert argvs(plan) == [
        ['claude', 'plugin', 'marketplace', 'add', 'example/market'],
        ['claude', 'plugin', 'install', 'alpha@example-market', '--scope', 'user'],
        ['claude', 'plugin', 'install', 'beta@example-market', '--scope', 'user'],
        ['claude', 'plugin', 'disable', 'beta@example-market', '--scope', 'user'],
        ['codex', 'plugin', 'add', 'gamma@openai-curated'],
        ['npm', 'install', '-g', '--prefix', '/home/example/.local', 'optimaizr@0.10.1'],
    ]
    assert plan['drift'] == []


def test_plan_in_sync_has_no_steps():
    plan = plugins.build_plan(desired(), matching_live(), {}, prefix='/p')
    assert plan['steps'] == [] and plan['drift'] == [] and plan['version_ahead'] == []


def test_plan_enable_disable_flip():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['enabled'] = False
    live['claude']['plugins']['beta@example-market']['enabled'] = True
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert argvs(plan) == [
        ['claude', 'plugin', 'enable', 'alpha@example-market', '--scope', 'user'],
        ['claude', 'plugin', 'disable', 'beta@example-market', '--scope', 'user'],
    ]


def test_plan_updates_old_version_and_sha_mismatch():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['version'] = '1.0.0'
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['sha'] = SHA2
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]


def test_plan_empty_expected_sha_compares_by_version_only():
    live = matching_live()
    live['claude']['plugins']['beta@example-market']['sha'] = SHA2
    assert plugins.build_plan(desired(), live, {}, prefix='/p')['steps'] == []


SYNTH_VER = 'c976f697a0dd'
SYNTH_A = SYNTH_VER + '0' * 8 + 'dc827c8a1b68c62c2563'
SYNTH_B = SYNTH_VER + '0' * 8 + '49a8b8b52626bfff20d2'


def _synthetic_manifest(sha):
    manifest = copy.deepcopy(MANIFEST)
    manifest['claude']['plugins']['alpha@example-market'].update(version=SYNTH_VER, sha=sha)
    return manifest


def test_plan_synthetic_shas_with_same_version_prefix_match_across_hosts():
    """Claude Code writes '<12-hex version>00000000<host-specific suffix>' for git-subdir plugins:
    the suffix differs per host, so two synthetic shas match when the version prefix does."""
    live = matching_live()
    live['claude']['plugins']['alpha@example-market'].update(version=SYNTH_VER, sha=SYNTH_B)
    plan = plugins.build_plan(desired(_synthetic_manifest(SYNTH_A)), live, {}, prefix='/p')
    assert plan['steps'] == [] and plan['info'] == []


def test_plan_synthetic_sha_with_other_version_prefix_is_stale():
    live = matching_live()
    other = 'aaa21dd8e098' + '0' * 8 + 'dc827c8a1b68c62c2563'
    live['claude']['plugins']['alpha@example-market'].update(version=SYNTH_VER, sha=other)
    plan = plugins.build_plan(desired(_synthetic_manifest(SYNTH_A)), live, {}, prefix='/p')
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]


def test_plan_real_commit_sha_still_compared_exactly():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['sha'] = SHA[:12] + 'b' * 28
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]


def test_plan_version_ahead_is_informational_not_drift():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['version'] = '1.3.0'
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert plan['steps'] == [] and plan['drift'] == []
    assert plan['version_ahead'] == ['alpha@example-market']


HASH_VERSION = 'abcdef012345'


def hash_versioned_manifest():
    manifest = copy.deepcopy(MANIFEST)
    manifest['claude']['plugins']['alpha@example-market'].update({'version': HASH_VERSION})
    return manifest


def test_commit_hash_versions_are_valid_plugin_versions_but_not_semver():
    assert plugins.valid_plugin_version(HASH_VERSION)
    assert plugins.valid_plugin_version('1.2.3')
    assert not plugins.valid_semver(HASH_VERSION)
    for bad in ('', 'latest', 'ABCDEF012345', 'abcdef', 'abcdef012345; rm', '1.0'):
        assert not plugins.valid_plugin_version(bad)
    value = desired(hash_versioned_manifest())
    assert value['manifest']['claude']['plugins']['alpha@example-market']['version'] == HASH_VERSION


def test_plan_commit_hash_version_matches_or_updates_without_ordering():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['version'] = HASH_VERSION
    assert plugins.build_plan(desired(hash_versioned_manifest()), live, {}, prefix='/p')['steps'] == []
    live['claude']['plugins']['alpha@example-market']['version'] = '1.2.3'
    plan = plugins.build_plan(desired(hash_versioned_manifest()), live, {}, prefix='/p')
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]
    assert plan['version_ahead'] == []


def test_plan_semver_live_against_hash_expected_never_counts_as_ahead():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['version'] = '9.9.9'
    plan = plugins.build_plan(desired(hash_versioned_manifest()), live, {}, prefix='/p')
    assert plan['version_ahead'] == []
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]


def test_plan_converged_update_does_not_loop():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['sha'] = SHA2
    state = {'converged': {'alpha@example-market': {
        'expected': {'version': '1.2.3', 'sha': SHA}, 'live': {'version': '1.2.3', 'sha': SHA2}}}}
    assert plugins.build_plan(desired(), live, state, prefix='/p')['steps'] == []
    # a different live sha than the converged one updates again
    live['claude']['plugins']['alpha@example-market']['sha'] = 'c' * 40
    assert len(plugins.build_plan(desired(), live, state, prefix='/p')['steps']) == 1
    # a changed expectation invalidates the converged record
    live['claude']['plugins']['alpha@example-market']['sha'] = SHA2
    changed = copy.deepcopy(MANIFEST)
    changed['claude']['plugins']['alpha@example-market']['sha'] = 'd' * 40
    assert len(plugins.build_plan(desired(changed), live, state, prefix='/p')['steps']) == 1


def _sha_versioned_loop():
    """A SHA-versioned plugin whose live version stays behind the manifest after `claude plugin update`."""
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['version'] = '111111111111'
    want = desired(hash_versioned_manifest())
    plan = plugins.build_plan(want, live, {}, prefix='/p')
    results = [{'harness': st['harness'], 'action': st['action'], 'target': st['target'], 'ok': True}
               for st in plan['steps']]
    return want, live, plan, results


def test_update_that_cannot_reach_the_wanted_version_is_converged_as_latest():
    want, live, plan, results = _sha_versioned_loop()
    assert argvs(plan) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]
    state = plugins.update_state({}, want, plan, results, live)
    assert state['converged']['alpha@example-market']['expected']['version'] == HASH_VERSION
    again = plugins.build_plan(want, live, state, prefix='/p')
    assert again['steps'] == []  # update is not re-run every cycle
    assert [(i['kind'], i['target']) for i in again['info']] == [('version_differs', 'alpha@example-market')]
    assert again['drift'] == []


def test_version_differs_is_info_in_pending_and_final_drift_never_a_pending_step():
    want, live, plan, results = _sha_versioned_loop()
    state = plugins.update_state({}, want, plan, results, live)
    again = plugins.build_plan(want, live, state, prefix='/p')
    kinds = [item['kind'] for item in plugins.pending_drift(again)]
    assert kinds == ['version_differs']
    assert [item['kind'] for item in plugins.final_drift(again, [])] == ['version_differs']


def test_converged_as_latest_is_retried_only_when_the_manifest_want_changes():
    want, live, plan, results = _sha_versioned_loop()
    state = plugins.update_state({}, want, plan, results, live)
    changed = hash_versioned_manifest()
    changed['claude']['plugins']['alpha@example-market']['version'] = '222222222222'
    retry = plugins.build_plan(desired(changed), live, state, prefix='/p')
    assert argvs(retry) == [['claude', 'plugin', 'update', 'alpha@example-market', '-y']]
    assert retry['info'] == []


def test_failed_update_is_not_recorded_as_converged():
    want, live, plan, _ = _sha_versioned_loop()
    results = [{'harness': 'claude', 'action': 'update', 'target': 'alpha@example-market', 'ok': False}]
    assert 'converged' not in plugins.update_state({}, want, plan, results, live)


def test_missing_wrong_enabled_and_extra_plugins_stay_blocking_not_info():
    live = matching_live()
    live['claude']['plugins']['alpha@example-market']['enabled'] = False
    del live['claude']['plugins']['beta@example-market']
    live['claude']['plugins']['old@example-market'] = {'enabled': True, 'version': '1.0.0', 'sha': ''}
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert plan['info'] == []
    assert {item['kind'] for item in plugins.pending_drift(plan)} == {'pending_step'}


def test_plan_removes_unmanaged_plugins_with_keep_data_and_marketplaces_last():
    live = matching_live()
    live['claude']['plugins']['old@example-market'] = {'enabled': True, 'version': '1.0.0', 'sha': ''}
    live['claude']['marketplaces']['stale-market'] = {'repo': 'example/stale'}
    live['codex']['plugins']['stale@openai-curated'] = {'enabled': True}
    plan = plugins.build_plan(desired(), live, {}, prefix='/p')
    assert argvs(plan) == [
        ['claude', 'plugin', 'uninstall', 'old@example-market', '--scope', 'user', '--keep-data'],
        ['codex', 'plugin', 'remove', 'stale@openai-curated'],
        ['claude', 'plugin', 'marketplace', 'remove', 'stale-market'],
    ]
    assert [step['data'] for step in plan['steps']] == [True, True, False]


def test_plan_never_removes_implicit_codex_marketplace():
    live = matching_live()
    live['codex']['marketplaces'] = {'openai-curated': {'repo': ''}}
    assert plugins.build_plan(desired(), live, {}, prefix='/p')['steps'] == []


def test_plan_codex_marketplace_add_for_explicit_repo():
    manifest = copy.deepcopy(MANIFEST)
    manifest['codex']['marketplaces']['extra-market'] = {'repo': 'example/codex-market'}
    manifest['codex']['plugins']['delta@extra-market'] = {'enabled': True}
    live = matching_live()
    plan = plugins.build_plan(desired(manifest), live, {}, prefix='/p')
    assert argvs(plan) == [
        ['codex', 'plugin', 'marketplace', 'add', 'example/codex-market'],
        ['codex', 'plugin', 'add', 'delta@extra-market'],
    ]


def test_plan_npm_removes_only_receiver_installed_packages():
    live = matching_live()
    live['npm']['installed'] = {'optimaizr': '0.9.0', 'foreign': '1.0.0', 'mine': '2.0.0'}
    state = {'npm': {'optimaizr': '0.9.0', 'mine': '2.0.0'}}
    plan = plugins.build_plan(desired(), live, state, prefix='/p')
    assert argvs(plan) == [
        ['npm', 'install', '-g', '--prefix', '/p', 'optimaizr@0.10.1'],
        ['npm', 'uninstall', '-g', '--prefix', '/p', 'mine'],
    ]
    assert all('foreign' not in ' '.join(argv) for argv in argvs(plan))


def test_plan_missing_cli_is_drift_without_steps():
    plan = plugins.build_plan(desired(), empty_live(cli=False), {}, prefix='/p')
    assert plan['steps'] == []
    kinds = {(item['harness'], item['kind']) for item in plan['drift']}
    assert kinds == {('claude', 'cli_missing'), ('codex', 'cli_missing'), ('npm', 'node_missing')}


def test_plan_ignores_sections_absent_from_manifest():
    manifest = {'version': 1, 'claude': MANIFEST['claude']}
    live = matching_live()
    live['codex']['plugins']['whatever@openai-curated'] = {'enabled': True}
    live['npm']['installed'] = {}
    plan = plugins.build_plan(desired(manifest), live, {'npm': {'x': '1.0.0'}}, prefix='/p')
    assert plan['steps'] == []


def test_plan_flags_steps_that_touch_data():
    plan = plugins.build_plan(desired(), empty_live(), {}, prefix='/p')
    assert not any(step['data'] for step in plan['steps'])


# --- runner ---------------------------------------------------------------------------------

def test_resolve_executable_uses_which_and_cmd_shims_on_windows():
    seen = []

    def which(name, path=None):
        seen.append(name)
        return {'claude': 'C:\\Users\\example\\AppData\\Roaming\\npm\\claude.cmd'}.get(name)

    assert plugins.resolve_executable('claude', which=which) == 'C:\\Users\\example\\AppData\\Roaming\\npm\\claude.cmd'
    assert plugins.resolve_executable('codex', which=which) is None
    assert seen == ['claude', 'codex']


@pytest.mark.parametrize('bad', ['a%b', 'a^b', 'a&b', 'a|b', 'a<b', 'a>b', 'a"b'])
def test_windows_argv_rejects_cmd_metacharacters(bad):
    with pytest.raises(ProtocolError):
        plugins.check_argv(['npm', 'install', '-g', '--prefix', 'C:\\x' + bad, 'p@1.0.0'], windows=True)
    plugins.check_argv(['npm', 'install', '-g', '--prefix', '/p', 'p@1.0.0'], windows=False)


def stub(dirpath, name, body='', exit_code=0):
    path = dirpath / name
    log = dirpath / 'argv.log'
    path.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys
        with open({str(log)!r}, 'a') as handle:
            handle.write(' '.join(sys.argv[1:]) + '\\n')
        {body}
        sys.exit({exit_code})
        """))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return log


@pytest.mark.skipif(os.name == 'nt', reason='stub CLIs are shebang scripts; Windows cannot exec them (PATHEXT resolution is covered by the which tests)')
def test_execute_runs_argv_without_a_shell_and_records_failures(tmp_path):
    log = stub(tmp_path, 'claude')
    stub(tmp_path, 'codex', exit_code=3)
    plan = {'steps': [
        {'harness': 'claude', 'action': 'install', 'target': 'a@m', 'argv': ['claude', 'plugin', 'install', 'a@m'], 'data': False},
        {'harness': 'codex', 'action': 'add', 'target': 'g@m', 'argv': ['codex', 'plugin', 'add', 'g@m'], 'data': False},
    ], 'drift': [], 'version_ahead': []}
    env = {'PATH': f'{tmp_path}{os.pathsep}{os.path.dirname(sys.executable)}', 'HOME': str(tmp_path)}
    results = plugins.execute_plan(plan, env=env, timeout=30)
    assert [r['ok'] for r in results] == [True, False]
    assert results[1]['target'] == 'g@m' and results[1]['kind'] == 'step_failed'
    # both stubs share one log: a failing step never aborts the ones after it
    assert log.read_text() == 'plugin install a@m\nplugin add g@m\n'


def test_execute_missing_executable_is_a_failed_step(tmp_path):
    plan = {'steps': [{'harness': 'claude', 'action': 'install', 'target': 'a@m',
                       'argv': ['claude', 'plugin', 'install', 'a@m'], 'data': False}], 'drift': [], 'version_ahead': []}
    results = plugins.execute_plan(plan, env={'PATH': str(tmp_path)}, timeout=5)
    assert results[0]['ok'] is False and results[0]['kind'] == 'cli_missing'


@pytest.mark.skipif(os.name == 'nt', reason='stub CLIs are shebang scripts; Windows cannot exec them (PATHEXT resolution is covered by the which tests)')
def test_execute_times_out(tmp_path):
    stub(tmp_path, 'claude', body='import time; time.sleep(30)')
    plan = {'steps': [{'harness': 'claude', 'action': 'install', 'target': 'a@m',
                       'argv': ['claude', 'plugin', 'install', 'a@m'], 'data': False}], 'drift': [], 'version_ahead': []}
    env = {'PATH': f'{tmp_path}{os.pathsep}{os.path.dirname(sys.executable)}'}
    results = plugins.execute_plan(plan, env=env, timeout=1)
    assert results[0]['ok'] is False and results[0]['kind'] == 'step_failed'


@pytest.mark.skipif(os.name == 'nt', reason='stub CLIs are shebang scripts; Windows cannot exec them (PATHEXT resolution is covered by the which tests)')
def test_execute_drops_posix_fd_state_from_environment(tmp_path):
    out = tmp_path / 'env.out'
    stub(tmp_path, 'claude', body=f"open({str(out)!r}, 'w').write(','.join(sorted(__import__('os').environ)))")
    plan = {'steps': [{'harness': 'claude', 'action': 'install', 'target': 'a@m',
                       'argv': ['claude', 'plugin', 'install', 'a@m'], 'data': False}], 'drift': [], 'version_ahead': []}
    env = {'PATH': f'{tmp_path}{os.pathsep}{os.path.dirname(sys.executable)}', 'X_POSIX_FD_STATE': '1'}
    plugins.execute_plan(plan, env=env, timeout=30)
    assert 'X_POSIX_FD_STATE' not in out.read_text()


# --- live state -----------------------------------------------------------------------------

def test_live_state_reads_user_scope_only_and_never_installpath(tmp_path):
    home = tmp_path
    (home / '.claude/plugins').mkdir(parents=True)
    (home / '.claude/plugins/installed_plugins.json').write_text(
        '{"version":2,"plugins":{"alpha@example-market":['
        '{"scope":"user","installPath":"/home/example/x","version":"1.2.3","gitCommitSha":"' + SHA + '"},'
        '{"scope":"project","installPath":"/p","version":"9.9.9"}]}}')
    (home / '.claude/plugins/known_marketplaces.json').write_text(
        '{"example-market":{"source":{"source":"github","repo":"example/market"},"installLocation":"/home/example/m"}}')
    (home / '.claude/settings.json').write_text('{"enabledPlugins":{"alpha@example-market":true}}')
    live = plugins.read_live(home, windows=False, which=lambda name, path=None: None, prefix=str(home / '.local'))
    assert live['claude']['plugins'] == {'alpha@example-market': {'enabled': True, 'version': '1.2.3', 'sha': SHA}}
    assert live['claude']['marketplaces'] == {'example-market': {'repo': 'example/market'}}
    assert 'installPath' not in repr(live)
    assert live['claude']['cli'] is False and live['npm']['available'] is False


def test_live_state_codex_toml_and_npm(tmp_path):
    (tmp_path / '.codex').mkdir()
    (tmp_path / '.codex/config.toml').write_text(
        'model = "x"\n[plugins."gamma@openai-curated"]\nenabled = true\n'
        '[plugins."off@openai-curated"]\nenabled = false\n')
    pkg = tmp_path / '.local/lib/node_modules/optimaizr'
    pkg.mkdir(parents=True)
    (pkg / 'package.json').write_text('{"name":"optimaizr","version":"0.10.1"}')
    live = plugins.read_live(tmp_path, windows=False, which=lambda name, path=None: '/bin/' + name,
                             prefix=str(tmp_path / '.local'))
    assert live['codex']['plugins'] == {'gamma@openai-curated': {'enabled': True}}
    assert live['npm']['installed'] == {'optimaizr': '0.10.1'}
    assert live['codex']['cli'] is True and live['npm']['available'] is True


def test_toml_fallback_parser_matches_tomllib(tmp_path):
    text = '[plugins."a@m"]\nenabled = true\n[other]\nenabled = true\n[plugins."b@m"]\nenabled = false # c\n'
    assert plugins.parse_codex_plugins_fallback(text) == {'a@m': True, 'b@m': False}


def test_live_state_tolerates_missing_and_corrupt_files(tmp_path):
    (tmp_path / '.claude/plugins').mkdir(parents=True)
    (tmp_path / '.claude/plugins/installed_plugins.json').write_text('{not json')
    live = plugins.read_live(tmp_path, windows=False, which=lambda name, path=None: None, prefix=str(tmp_path))
    assert live['claude']['plugins'] == {} and live['codex']['plugins'] == {}


# --- state ----------------------------------------------------------------------------------

def test_update_state_tracks_npm_and_converged(tmp_path):
    want = desired()
    plan = plugins.build_plan(want, empty_live(), {}, prefix='/p')
    results = [{'target': step['target'], 'harness': step['harness'], 'action': step['action'], 'ok': True}
               for step in plan['steps']]
    live_after = matching_live()
    live_after['claude']['plugins']['alpha@example-market']['sha'] = SHA2
    state = plugins.update_state({}, want, plan, results, live_after)
    assert state['npm'] == {'optimaizr': '0.10.1'}
    # version equal, sha differs: only recorded when the step was an update
    assert 'alpha@example-market' not in state.get('converged', {})
    plan = {'steps': [{'harness': 'claude', 'action': 'update', 'target': 'alpha@example-market',
                       'argv': ['claude', 'plugin', 'update', 'alpha@example-market', '-y'], 'data': False}],
            'drift': [], 'version_ahead': []}
    results = [{'target': 'alpha@example-market', 'harness': 'claude', 'action': 'update', 'ok': True}]
    state = plugins.update_state(state, want, plan, results, live_after)
    assert state['converged']['alpha@example-market'] == {
        'expected': {'version': '1.2.3', 'sha': SHA}, 'live': {'version': '1.2.3', 'sha': SHA2}}


def test_update_state_forgets_failed_and_removed_npm(tmp_path):
    want = desired()
    state = {'npm': {'mine': '2.0.0', 'optimaizr': '0.9.0'}}
    plan = {'steps': [
        {'harness': 'npm', 'action': 'uninstall', 'target': 'mine', 'argv': [], 'data': False},
        {'harness': 'npm', 'action': 'install', 'target': 'optimaizr', 'argv': [], 'data': False}],
        'drift': [], 'version_ahead': []}
    results = [{'target': 'mine', 'harness': 'npm', 'action': 'uninstall', 'ok': True},
               {'target': 'optimaizr', 'harness': 'npm', 'action': 'install', 'ok': False}]
    new = plugins.update_state(state, want, plan, results, matching_live())
    assert new['npm'] == {'optimaizr': '0.9.0'}
    assert state['npm'] == {'mine': '2.0.0', 'optimaizr': '0.9.0'}  # input is not mutated


def test_state_roundtrip_and_corruption(tmp_path):
    assert plugins.load_state(tmp_path) == {}
    plugins.save_state(tmp_path, {'npm': {'optimaizr': '0.10.1'}})
    assert plugins.load_state(tmp_path) == {'npm': {'optimaizr': '0.10.1'}}
    (tmp_path / 'plugins.json').write_text('{broken')
    assert plugins.load_state(tmp_path) == {}


def test_final_drift_combines_plan_drift_and_failures():
    plan = {'steps': [], 'drift': [{'harness': 'claude', 'kind': 'cli_missing', 'target': ''}], 'version_ahead': []}
    results = [{'target': 'a@m', 'harness': 'claude', 'action': 'install', 'ok': False, 'kind': 'step_failed'}]
    drift = plugins.final_drift(plan, results)
    assert {(item['kind'], item['target']) for item in drift} == {('cli_missing', ''), ('step_failed', 'a@m')}
    assert plugins.final_drift({'steps': [], 'drift': [], 'version_ahead': []}, []) == []


def test_pending_drift_lists_unexecuted_steps_and_plan_drift():
    plan = plugins.build_plan(desired(), empty_live(cli=False), {}, prefix='/p')
    assert {item['kind'] for item in plugins.pending_drift(plan)} == {'cli_missing', 'node_missing'}
    plan = plugins.build_plan(desired(), empty_live(), {}, prefix='/p')
    pending = plugins.pending_drift(plan)
    assert len(pending) == len(plan['steps']) and {item['kind'] for item in pending} == {'pending_step'}
    assert plugins.pending_drift(plugins.build_plan(desired(), matching_live(), {}, prefix='/p')) == []


# ---- orchestration helpers: tool_env, step_timeout, summarize, resolve_executable ----

def test_tool_env_posix_appends_user_tool_dirs_once():
    env = {'PATH': '/usr/bin:/bin'}
    new = plugins.tool_env(env, '/home/example', prefix='/home/example/.local', windows=False)
    assert new['PATH'] == '/usr/bin:/bin:/home/example/.local/bin'
    again = plugins.tool_env(new, '/home/example', prefix='/home/example/.local', windows=False)
    assert again['PATH'] == new['PATH']
    assert env == {'PATH': '/usr/bin:/bin'}  # input is not mutated


def test_tool_env_windows_uses_semicolons_and_npm_prefix():
    env = {'PATH': r'C:\Windows\System32'}
    new = plugins.tool_env(env, r'C:\Users\example', prefix=r'C:\Users\example\AppData\Roaming\npm', windows=True)
    assert new['PATH'] == r'C:\Windows\System32;C:\Users\example\AppData\Roaming\npm'


def test_tool_env_node_dir_goes_first_once():
    node = r'C:\Users\example\node'
    env = {'PATH': r'C:\shim;' + node, 'KSTACK_NODE_DIR': node}
    new = plugins.tool_env(env, r'C:\Users\example', prefix=r'C:\npm', windows=True)
    assert new['PATH'] == node + r';C:\shim;C:\npm'
    assert plugins.tool_env(new, r'C:\Users\example', prefix=r'C:\npm', windows=True)['PATH'] == new['PATH']


def test_tool_env_ignores_relative_node_dir():
    env = {'PATH': '/usr/bin', 'KSTACK_NODE_DIR': 'node/bin'}
    new = plugins.tool_env(env, '/home/example', prefix='/home/example/.local', windows=False)
    assert 'node/bin' not in new['PATH'].split(':')


def test_step_timeout_default_override_and_bounds():
    assert plugins.step_timeout({}) == plugins.STEP_TIMEOUT
    assert plugins.step_timeout({'KSTACK_APPLY_PLUGIN_TIMEOUT': '45'}) == 45
    for bad in ('0', '3601', '-5', 'abc', '', '1.5'):
        assert plugins.step_timeout({'KSTACK_APPLY_PLUGIN_TIMEOUT': bad}) == plugins.STEP_TIMEOUT


def test_summarize_hides_argv_unless_asked():
    plan = {'steps': [{'harness': 'claude', 'action': 'install', 'target': 'a@m',
                       'argv': ['claude', 'plugin', 'install', 'a@m'], 'data': {}}],
            'drift': [], 'version_ahead': []}
    assert plugins.summarize(plan) == [{'harness': 'claude', 'action': 'install', 'target': 'a@m'}]
    assert plugins.summarize(plan, argv=True)[0]['argv'] == ['claude', 'plugin', 'install', 'a@m']


def test_windows_cmd_shim_is_resolved_through_injected_which(tmp_path):
    seen = []

    def which(name):
        return {'claude': r'C:\Users\example\AppData\Roaming\npm\claude.cmd'}.get(name)

    def run(argv, **kwargs):
        seen.append((argv, kwargs))
        return type('R', (), {'returncode': 0})()

    plan = {'steps': [{'harness': 'claude', 'action': 'install', 'target': 'a@m',
                       'argv': ['claude', 'plugin', 'install', 'a@m', '--scope', 'user'], 'data': {}}],
            'drift': [], 'version_ahead': []}
    results = plugins.execute_plan(plan, env={'PATH': ''}, timeout=5, windows=True, which=which, run=run)
    assert results[0]['ok'] is True
    assert seen[0][0][0].endswith('claude.cmd')
    assert seen[0][1].get('shell', False) is False


def test_repo_manifest_plan_on_an_empty_home_is_pinned():
    """Characterization: what a fresh host converges to from plugins/manifest.json."""
    import json
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / 'plugins/manifest.json').read_text())
    plan = plugins.build_plan(desired(manifest), empty_live(), {}, prefix='/home/example/.local')
    assert plan['drift'] == [] and plan['version_ahead'] == []
    assert [' '.join(step['argv']) for step in plan['steps']] == [
        'claude plugin marketplace add anthropics/claude-plugins-official',
        'claude plugin marketplace add blendbunjaku/optimaizr',
        'claude plugin install context7@claude-plugins-official --scope user',
        'claude plugin disable context7@claude-plugins-official --scope user',
        'claude plugin install github@claude-plugins-official --scope user',
        'claude plugin disable github@claude-plugins-official --scope user',
        'claude plugin install optimaizr@optimaizr --scope user',
        'claude plugin install rust-analyzer-lsp@claude-plugins-official --scope user',
        'claude plugin install serena@claude-plugins-official --scope user',
        'npm install -g --prefix /home/example/.local optimaizr@0.10.1',
    ]


# --- total plugin time budget ---------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _steps(count):
    return {'steps': [{'harness': 'claude', 'action': 'install', 'target': f'p{index}@m',
                       'argv': ['claude', 'plugin', 'install', f'p{index}@m'], 'data': False}
                      for index in range(count)], 'drift': [], 'version_ahead': []}


def test_execute_caps_each_step_to_the_remaining_budget_and_skips_the_rest_once_spent():
    clock, seen = _Clock(), []

    def run(argv, **kwargs):
        seen.append(kwargs['timeout'])
        clock.now += 60
        return types.SimpleNamespace(returncode=0)

    results = plugins.execute_plan(_steps(4), env={'PATH': ''}, timeout=300, which=lambda name: name,
                                   run=run, budget=100, clock=clock)
    assert seen == [100, 40]
    assert [item['ok'] for item in results] == [True, True, False, False]
    # a step that never ran is reported as incomplete, so the drift stays blocking and the push is not "applied"
    assert [item['kind'] for item in results[2:]] == ['step_failed', 'step_failed']
    assert [item['target'] for item in results[2:]] == ['p2@m', 'p3@m']


def test_execute_without_a_budget_keeps_the_per_step_timeout():
    seen = []
    plugins.execute_plan(_steps(2), env={'PATH': ''}, timeout=300, which=lambda name: name,
                         run=lambda argv, **kw: (seen.append(kw['timeout']), types.SimpleNamespace(returncode=0))[1])
    assert seen == [300, 300]


def test_plugin_budget_default_and_override():
    assert plugins.plugin_budget({}) == plugins.TOTAL_BUDGET == 600
    assert plugins.plugin_budget({'KSTACK_APPLY_PLUGIN_BUDGET': '90'}) == 90
    for bad in ('0', '-5', 'abc', '', '99999', '1.5'):
        assert plugins.plugin_budget({'KSTACK_APPLY_PLUGIN_BUDGET': bad}) == plugins.TOTAL_BUDGET


def test_reconcile_runs_steps_under_the_budget_and_leaves_skipped_steps_as_drift(tmp_path, monkeypatch):
    captured = {}
    plan = dict(_steps(2), info=[])

    def fake_execute(plan_, **kwargs):
        captured.update(kwargs)
        return [{'harness': s['harness'], 'action': s['action'], 'target': s['target'], 'ok': False, 'kind': 'step_failed'}
                for s in plan_['steps']]

    monkeypatch.setattr(plugins, 'execute_plan', fake_execute)
    monkeypatch.setattr(plugins, 'make_plan', lambda *a, **k: (plan, {'PATH': ''}, {}, ''))
    monkeypatch.setattr(plugins, 'read_live', lambda *a, **k: {})
    monkeypatch.setattr(plugins, 'load_state', lambda *a, **k: {})
    monkeypatch.setattr(plugins, 'update_state', lambda state, *a, **k: state)
    env = {'PATH': str(tmp_path), 'KSTACK_APPLY_PLUGIN_BUDGET': '77'}
    report = plugins.reconcile({'execute': True, 'manifest': {}}, tmp_path, tmp_path, env=env, windows=False,
                               which=lambda name: name)
    assert captured['budget'] == 77
    assert {item['target'] for item in report['drift']} == {'p0@m', 'p1@m'}


def _with_unmanaged(harness='codex', names=('vendor-bundled',)):
    manifest = copy.deepcopy(MANIFEST)
    for name in names:
        manifest[harness]['marketplaces'][name] = {'unmanaged': True}
    return manifest


def test_check_accepts_unmanaged_marketplace():
    result = desired(_with_unmanaged())
    assert result['manifest']['codex']['marketplaces']['vendor-bundled'] == {'unmanaged': True}


@pytest.mark.parametrize('entry', [
    {'unmanaged': False},
    {'unmanaged': 'yes'},
    {'unmanaged': 1},
    {'unmanaged': True, 'repo': 'example/market'},
    {'unmanaged': True, 'implicit': True},
])
def test_check_rejects_invalid_unmanaged_entry(entry):
    manifest = copy.deepcopy(MANIFEST)
    manifest['codex']['marketplaces']['vendor-bundled'] = entry
    with pytest.raises(ProtocolError):
        desired(manifest)


def test_check_rejects_plugin_from_unmanaged_marketplace():
    manifest = _with_unmanaged()
    manifest['codex']['plugins']['delta@vendor-bundled'] = {'enabled': True}
    with pytest.raises(ProtocolError):
        desired(manifest)


def test_plan_leaves_unmanaged_codex_plugins_and_marketplace_alone():
    live = matching_live()
    live['codex']['marketplaces'] = {'vendor-bundled': {'repo': ''}}
    live['codex']['plugins'].update({'browser@vendor-bundled': {'enabled': True},
                                     'stale@openai-curated': {'enabled': True}})
    plan = plugins.build_plan(desired(_with_unmanaged()), live, {}, prefix='/p')
    assert argvs(plan) == [['codex', 'plugin', 'remove', 'stale@openai-curated']]


def test_plan_never_adds_unmanaged_marketplace_missing_on_host():
    plan = plugins.build_plan(desired(_with_unmanaged()), matching_live(), {}, prefix='/p')
    assert plan['steps'] == []


def test_check_rejects_unmanaged_claude_marketplace():
    # claude settings keys (enabledPlugins, extraKnownMarketplaces) are replaced 1:1,
    # so an exception there could not be honoured.
    with pytest.raises(ProtocolError):
        desired(_with_unmanaged('claude', ('local-market',)))
