"""Drift detection for the generated hook files (agy owned entries, pi extension, opencode plugin)."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_apply import adapters
from kstack_apply.protocol import ProtocolError

NOGUARD = lambda path: None  # noqa: E731


def entry(identity='hook-one', **options):
    return {'id': identity, 'event': 'stop', 'program': 'tool', 'args': [], 'timeout_sec': 3,
            'fail_open': True, **options}


def make_cfg(tmp_path):
    paths = {'agy': tmp_path / 'agy.json', 'pi': tmp_path / 'pi.ts', 'opencode': tmp_path / 'oc.js'}
    return SimpleNamespace(paths=paths, adopt=False)


def apply(cfg, desired_entries, old=None):
    """Plan, perform the file operations and return the next inventory slice (entries, generated)."""
    old = old or {'entries': {}}
    desired = {'entries': desired_entries}
    ops, inventory, _merged, digests = adapters.plan_extra(cfg, desired, old, {}, False, NOGUARD)
    for op in ops:
        Path(op['path']).write_bytes(op['content'])
    return {'entries': {**old['entries'], **inventory}, 'generated': digests}


def test_plan_extra_records_a_digest_per_written_harness(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {h: [entry()] for h in adapters.EXTRA_HARNESSES})
    assert set(state['generated']) == {'agy', 'pi', 'opencode'}
    assert all(len(value) == 64 and set(value) <= set('0123456789abcdef') for value in state['generated'].values())


def test_no_drift_right_after_an_apply(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {h: [entry()] for h in adapters.EXTRA_HARNESSES})
    assert adapters.drift(cfg, state, NOGUARD) == []


@pytest.mark.parametrize('harness', ['pi', 'opencode'])
def test_a_local_edit_of_a_generated_file_is_drift(tmp_path, harness):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {harness: [entry()]})
    path = cfg.paths[harness]
    path.write_bytes(path.read_bytes() + b'// local edit\n')
    assert adapters.drift(cfg, state, NOGUARD) == [str(path)]


@pytest.mark.parametrize('harness', ['pi', 'opencode', 'agy'])
def test_a_missing_file_is_drift(tmp_path, harness):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {harness: [entry()]})
    cfg.paths[harness].unlink()
    assert adapters.drift(cfg, state, NOGUARD) == [str(cfg.paths[harness])]


def test_a_noop_apply_still_records_the_digest(tmp_path):
    cfg = make_cfg(tmp_path)
    first = apply(cfg, {'pi': [entry()]})
    again = apply(cfg, {'pi': [entry()]}, first)
    assert again['generated'] == first['generated'] and again['generated']


def test_agy_foreign_keys_are_not_drift(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'agy': [entry()]})
    root = json.loads(cfg.paths['agy'].read_text(encoding='utf-8'))
    root['user-hook'] = {'Stop': [{'type': 'command', 'command': 'echo', 'timeout': 1}]}
    cfg.paths['agy'].write_bytes(json.dumps(root, indent=4).encode('utf-8'))
    assert adapters.drift(cfg, state, NOGUARD) == []


def test_agy_edit_of_an_owned_entry_is_drift(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'agy': [entry()]})
    root = json.loads(cfg.paths['agy'].read_text(encoding='utf-8'))
    root['hook-one']['Stop'][0]['command'] = 'tampered'
    cfg.paths['agy'].write_bytes(json.dumps(root).encode('utf-8'))
    assert adapters.drift(cfg, state, NOGUARD) == [str(cfg.paths['agy'])]


def test_agy_unparseable_file_is_drift(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'agy': [entry()]})
    cfg.paths['agy'].write_bytes(b'{not json')
    assert adapters.drift(cfg, state, NOGUARD) == [str(cfg.paths['agy'])]


def test_no_digest_without_entries_and_no_drift_for_an_unowned_harness(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'pi': []})
    assert state['generated'] == {}
    assert adapters.drift(cfg, state, NOGUARD) == []
    cfg.paths['pi'].write_bytes(b'hand written\n')
    assert adapters.drift(cfg, state, NOGUARD) == []


def test_owned_entries_without_a_recorded_digest_self_heal_as_drift(tmp_path):
    """A receiver upgraded in place has ids but no digests: one repair apply records them."""
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'pi': [entry()]})
    legacy = {'entries': state['entries']}
    assert adapters.drift(cfg, legacy, NOGUARD) == [str(cfg.paths['pi'])]
    healed = apply(cfg, {'pi': [entry()]}, legacy)
    assert adapters.drift(cfg, healed, NOGUARD) == []


def test_unreadable_file_state_counts_as_drift(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'pi': [entry()]})
    cfg.paths['pi'].unlink()
    cfg.paths['pi'].mkdir()
    assert adapters.drift(cfg, state, NOGUARD) == [str(cfg.paths['pi'])]


def test_guard_violations_count_as_drift(tmp_path):
    cfg = make_cfg(tmp_path)
    state = apply(cfg, {'pi': [entry()]})

    def guard(path):
        raise ProtocolError('symlinked ancestor')
    assert adapters.drift(cfg, state, guard) == [str(cfg.paths['pi'])]


# ---------------------------------------------------------------- inventory validation

@pytest.mark.parametrize('generated', [
    [], 'x', {'claude': 'a' * 64}, {'pi': 'short'}, {'pi': 'A' * 64}, {'pi': 5},
])
def test_inventory_rejects_malformed_generated_digests(tmp_path, generated):
    from kstack_apply import core
    state = tmp_path / 'state'
    state.mkdir()
    (state / 'inventory.json').write_bytes(json.dumps(
        {'files': [], 'symlinks': [], 'entries': {}, 'exclusive': [], 'generated': generated}).encode())
    with pytest.raises(ProtocolError):
        core.inventory(SimpleNamespace(state=state, in_skills=lambda path: False, target=lambda raw: raw))


def test_inventory_accepts_a_legacy_file_without_digests_and_valid_ones(tmp_path):
    from kstack_apply import core
    state = tmp_path / 'state'
    state.mkdir()
    cfg = SimpleNamespace(state=state, in_skills=lambda path: False, target=lambda raw: raw)
    base = {'files': [], 'symlinks': [], 'entries': {}, 'exclusive': []}
    (state / 'inventory.json').write_bytes(json.dumps(base).encode())
    assert 'generated' not in core.inventory(cfg)
    (state / 'inventory.json').write_bytes(json.dumps({**base, 'generated': {'pi': 'a' * 64}}).encode())
    assert core.inventory(cfg)['generated'] == {'pi': 'a' * 64}
