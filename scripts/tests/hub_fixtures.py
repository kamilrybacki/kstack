"""Frozen manifests for fixture repos that only carry pi/extensions files.

The real hub/bundle.json also maps claude-home/, which these fixture repos do not have; the
real manifest is exercised against this repository in test_kstack_hub_bundle_parity.
"""
import json

PI_ONLY_MANIFEST = json.dumps({
    'version': 1,
    'exclude': ['__pycache__', '*.pyc', '.*'],
    'files': [{'root': 'pi/extensions', 'pattern': '*.ts', 'recursive': False,
               'target': '.pi/agent/extensions', 'harness': 'pi'}],
    'symlinks': [],
}).encode()
