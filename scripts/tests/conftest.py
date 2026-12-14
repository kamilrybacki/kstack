"""Session setup: hub/rendered is a build artifact (scripts/render-instructions.sh), not tracked.

Tests that build the real hub/bundle.json need it. When it is missing, render it here if
rulesync is installed; otherwise stop with an explicit instruction instead of failing every
bundle test with a confusing manifest error. CI renders it before pytest (and ships it to the
Windows job as an artifact), so this fallback only matters for local runs.
"""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
RENDERED = ROOT / 'hub/rendered'
FILES = ('claude/CLAUDE.md', 'codex/AGENTS.md', 'pi/AGENTS.md')
HINT = 'run `npm ci && bash scripts/render-instructions.sh hub/rendered` first'


def pytest_sessionstart(session):
    if all((RENDERED / rel).is_file() for rel in FILES):
        return
    bash = shutil.which('bash')
    if sys.platform != 'win32' and bash and (ROOT / 'node_modules/.bin/rulesync').exists():
        proc = subprocess.run([bash, str(ROOT / 'scripts/render-instructions.sh'), str(RENDERED)],
                              capture_output=True, text=True)
        if proc.returncode == 0:
            return
        pytest.exit(f'hub/rendered could not be rendered:\n{proc.stdout}{proc.stderr}', returncode=2)
    pytest.exit(f'hub/rendered is missing and cannot be rendered here: {HINT}', returncode=2)
