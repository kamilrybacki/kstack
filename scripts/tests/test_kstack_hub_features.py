"""Capability gating: the hub sends agy/pi/opencode hooks and opencode agents only to receivers that advertise them."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

from kstack_hub.bundle import build_bundle  # noqa: E402
from kstack_hub.hooks import render_entries  # noqa: E402

ISSUED = '2026-01-01T00:00:00Z'
HOME = '/home/example'
PROFILE = {'host': 'main-host', 'home': HOME, 'kstack_root': f'{HOME}/Code/kstack',
           'harnesses': ['claude', 'codex', 'agy', 'pi', 'opencode']}
FEATURES = ['hooks-v2', 'opencode-agents-v1']
AGENT_DIR = '.config/opencode/agent/'
REGISTRY = json.loads((ROOT / 'hooks/registry.json').read_text(encoding='utf-8'))


def header(bundle):
    return json.loads(bundle.raw)['managed']


def upgrade_notes(bundle):
    return [n for n in bundle.summary['notes'] if n.startswith('receiver_upgrade_needed')]


def test_without_features_extra_harnesses_stay_empty_and_note_the_upgrade():
    bundle = build_bundle(ROOT, PROFILE, 1, ISSUED)
    entries = header(bundle)['entries']
    assert [entries[h] for h in ('agy', 'pi', 'opencode')] == [[], [], []]
    assert entries['claude'] and entries['codex']
    assert upgrade_notes(bundle)


def test_without_features_the_agent_mapping_is_withheld_and_noted():
    bundle = build_bundle(ROOT, PROFILE, 1, ISSUED)
    assert not [f for f in header(bundle)['files'] if f['target'].startswith(AGENT_DIR)]
    assert any('opencode agents' in n for n in upgrade_notes(bundle))


def test_with_features_everything_is_sent_and_no_upgrade_note():
    bundle = build_bundle(ROOT, PROFILE, 1, ISSUED, features=FEATURES)
    managed_ = header(bundle)
    for harness in ('agy', 'pi', 'opencode'):
        assert [e['id'] for e in managed_['entries'][harness]] == [
            h['id'] for h in REGISTRY['hooks'] if harness in h['harnesses']]
    assert [f['target'] for f in managed_['files'] if f['target'].startswith(AGENT_DIR)] == [
        AGENT_DIR + 'reviewer.md']
    assert upgrade_notes(bundle) == []


def test_hooks_v2_alone_does_not_send_agents():
    bundle = build_bundle(ROOT, PROFILE, 1, ISSUED, features=['hooks-v2'])
    assert header(bundle)['entries']['pi']
    assert not [f for f in header(bundle)['files'] if f['target'].startswith(AGENT_DIR)]
    assert any('opencode agents' in n for n in upgrade_notes(bundle))


def test_agents_feature_alone_does_not_send_hooks():
    bundle = build_bundle(ROOT, PROFILE, 1, ISSUED, features=['opencode-agents-v1'])
    assert header(bundle)['entries']['pi'] == []
    assert [f for f in header(bundle)['files'] if f['target'].startswith(AGENT_DIR)]


@pytest.mark.parametrize('features', [None, [], ['unrelated-v9']])
def test_unknown_or_missing_features_match_todays_bundle(features):
    baseline = build_bundle(ROOT, PROFILE, 1, ISSUED)
    other = build_bundle(ROOT, PROFILE, 1, ISSUED, features=features)
    assert other.summary['identity'] == baseline.summary['identity']
    assert other.raw == baseline.raw


def test_no_note_when_nothing_is_withheld():
    profile = {**PROFILE, 'harnesses': ['claude', 'codex']}
    assert upgrade_notes(build_bundle(ROOT, profile, 1, ISSUED)) == []


def test_no_note_for_a_profile_without_opencode_when_agents_are_missing():
    profile = {**PROFILE, 'harnesses': ['claude', 'pi']}
    assert not any('opencode agents' in n for n in upgrade_notes(build_bundle(ROOT, profile, 1, ISSUED)))


def test_status_bundle_is_unaffected():
    assert build_bundle(ROOT, PROFILE, 0, ISSUED, 'status').summary['notes'] == []


def test_render_entries_features_gate_only_the_new_harnesses():
    old, old_notes = render_entries(REGISTRY, PROFILE['harnesses'], HOME, PROFILE['kstack_root'])
    new, new_notes = render_entries(REGISTRY, PROFILE['harnesses'], HOME, PROFILE['kstack_root'],
                                    features=['hooks-v2'])
    assert old['claude'] == new['claude'] and old['codex'] == new['codex']
    assert [old[h] for h in ('agy', 'pi', 'opencode')] == [[], [], []]
    assert all(new[h] for h in ('agy', 'pi', 'opencode'))
    assert any(n.startswith('receiver_upgrade_needed') for n in old_notes)
    assert not any(n.startswith('receiver_upgrade_needed') for n in new_notes)


def test_render_entries_new_harness_entry_shape_matches_claude():
    entries, _ = render_entries(REGISTRY, ['claude', 'pi'], HOME, PROFILE['kstack_root'], features=['hooks-v2'])
    strip = lambda items: [{k: v for k, v in e.items() if k != 'args'} for e in items]  # noqa: E731
    assert set(strip(entries['pi'])[0]) == set(strip(entries['claude'])[0])
    assert 'pi' in entries['pi'][0]['args']
