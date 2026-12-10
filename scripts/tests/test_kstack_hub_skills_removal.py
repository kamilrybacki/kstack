"""Skills left kstack-hub (splicedock serves them): the hub no longer ships them, and a host that had
them managed loses them on the next generation, because kstack-apply prunes managed paths a later
generation drops. Runs through the fake `ssh` shim from test_kstack_hub_reconcile."""
import json
from pathlib import Path
import sys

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


def test_skills_managed_in_generation_n_are_pruned_in_n_plus_1(lab):
    current = json.loads((ROOT / 'hub/bundle.json').read_text(encoding='utf-8'))
    legacy = dict(current, files=[LEGACY_SKILLS] + current['files'])
    write(lab.repo / 'hub/bundle.json', json.dumps(legacy).encode())
    write(lab.repo / 'skills/alpha/SKILL.md', b'alpha\n')
    write(lab.repo / 'skills/beta/SKILL.md', b'beta\n')
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert results['main-host']['status'] == 'applied' and results['main-host']['generation'] == 1
    assert (home / '.claude/skills/alpha/SKILL.md').read_bytes() == b'alpha\n'
    assert (home / '.claude/skills/beta/SKILL.md').exists()
    user_skill = home / '.claude/skills/mine/SKILL.md'   # never managed: must survive the prune
    write(user_skill, b'mine\n')

    write(lab.repo / 'hub/bundle.json', (ROOT / 'hub/bundle.json').read_bytes())
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert results['main-host']['status'] == 'applied' and results['main-host']['generation'] == 2
    assert not (home / '.claude/skills/alpha/SKILL.md').exists()
    assert not (home / '.claude/skills/beta/SKILL.md').exists()
    assert user_skill.read_bytes() == b'mine\n'
    assert (home / '.pi/agent/extensions/alpha.ts').read_bytes() == b'alpha\n'
