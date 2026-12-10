"""Exercise the POSIX entry point through an installed launcher symlink."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs POSIX symlinks, modes or flock; Windows covered by test_kstack_apply_windows.py")


@pytest.mark.skipif(os.name != "posix", reason="the executable launcher is POSIX")
def test_forced_command_ignores_argv(tmp_path):
    source = Path(__file__).resolve().parents[1] / "kstack-apply"
    launcher = tmp_path / "kstack-apply"
    launcher.symlink_to(source)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": os.pathsep.join((str(Path(sys.executable).parent), os.defpath)),
        "HOME": str(home),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "KSTACK_HOST_ID": "main-host",
    }

    completed = subprocess.run(
        [launcher, "--help", "recover"],
        input=b"",
        capture_output=True,
        env=env,
        check=False,
        timeout=10,
    )

    result = json.loads(completed.stdout)
    assert completed.returncode != 0
    assert result["ok"] is False
    assert result["op"] is None
    assert not (tmp_path / "state").exists()
