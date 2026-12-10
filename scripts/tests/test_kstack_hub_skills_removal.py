"""Skills left kstack-hub (splicedock serves them): the hub no longer ships them, and a host that had
them managed loses them on the next generation, because kstack-apply prunes managed paths a later
generation drops. Runs through the fake `ssh` shim from test_kstack_hub_reconcile."""
import json
from pathlib import Path
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kstack_hub.manifest import collect, load_manifest  # noqa: E402
from test_kstack_hub_reconcile import ROOT, Lab, lab, write  # noqa: E402,F401

LEGACY_SKILLS = {'root': 'skills', 'pattern': '*', 'recursive': True, 'target': '.claude/skills'}


def test_real_manifest_ships_no_skills():
    manifest = json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))
    roots = {entry['root'] for entry in manifest['files'] + manifest['symlinks']}
    assert not any(root == 'skills' or root.startswith('skills/') for root in roots)
    files, symlinks = collect(ROOT, load_manifest(ROOT / 'hub/bundle.json'))
    for item in files + symlinks:
        assert not item.source.startswith('skills/') and '/skills/' not in '/' + item.target


def test_a_manifest_that_maps_into_claude_skills_is_rejected_and_nothing_is_written(lab):
    current = json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))
    legacy = dict(current, files=[LEGACY_SKILLS] + current['files'])
    write(lab.repo / 'hub/bundle.json', json.dumps(legacy).encode())
    write(lab.repo / 'skills/alpha/SKILL.md', b'alpha\n')
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert proc.returncode != 0 or results['main-host']['status'] != 'applied'
    assert not (home / '.claude/skills').exists()
