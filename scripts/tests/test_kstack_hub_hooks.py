"""needs_checkout() reads a hook command the same way rendering does (shlex), so quoting matches."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_hub.hooks import needs_checkout  # noqa: E402


@pytest.mark.parametrize('command', [
    '$HOME/Code/kstack/hooks/x.sh --flag',
    '"$HOME/Code/kstack/hooks/x.sh" --flag',
    "python3 '$HOME/Code/kstack/hooks/x.py' {harness}",
    '$HOME/Code/kstack'])
def test_points_into_checkout(command):
    assert needs_checkout(command) is True


@pytest.mark.parametrize('command', [
    '$HOME/bin/x.sh', '"$HOME/Code/kstack-other/x.sh"', '"$HOME/Code/kstack/x.sh', '', None, 42])
def test_does_not_point_into_checkout(command):
    # An unbalanced quote does not parse: rendering rejects it, so it needs no checkout here.
    assert needs_checkout(command) is False
