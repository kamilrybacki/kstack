"""core.execute must hand the config's Windows flag (not os.name) to the rollback case-folding helpers.

Runs in-process with Config(windows=True) on Linux. validate_record rejects a metadata path spelled in another
case here, so the wiring is proven by spying on the helpers; their case-folding itself is covered directly in
test_kstack_apply_path_keys.py. Fixtures only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_kstack_apply_integration import archive, client  # noqa: F401  (client is a fixture)
from test_kstack_apply_authoritative import managed
from test_kstack_apply_fixes3 import header_for

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='asserts the injected windows=True flag, which is os.name on a real Windows host')


def test_execute_rollback_passes_the_config_windows_flag_to_the_case_helpers(client, monkeypatch):
    from kstack_apply import core
    first = archive([('payload', 'file', b'version 1')])
    second = archive([('payload', 'file', b'version 2')])
    desired = managed(client, [('payload', 'tool')])
    assert client(bundle=first, managed=desired, generation=1)[0].returncode == 0
    assert client(bundle=second, managed=desired, generation=2)[0].returncode == 0
    cfg = core.Config(dict(client.env), windows=True)
    calls = []
    for name in ('merges_by_key', 'take_merge', 'find_op'):
        real = getattr(core, name)

        def spy(*args, _real=real, _name=name, **kwargs):
            result = _real(*args, **kwargs)
            calls.append((_name, args[-1], result))
            return result
        monkeypatch.setattr(core, name, spy)

    result = {}
    core.execute(header_for(first, desired, 3, op='rollback'), first, cfg, result)

    assert (client.home / 'tool').read_bytes() == b'version 1'
    names = {name for name, _, _ in calls}
    assert {'merges_by_key', 'find_op'} <= names, calls
    assert all(flag is True for _, flag, _ in calls), calls
    found = [op for name, _, op in calls if name == 'find_op']
    assert found and found[0] is not None and found[0]['path'] == str(cfg.state / 'inventory.json')
