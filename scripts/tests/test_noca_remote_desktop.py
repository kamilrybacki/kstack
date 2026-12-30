import base64
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
from pathlib import Path
import time

import pytest


@pytest.fixture
def desktop(tmp_path):
    script = Path(__file__).resolve().parents[1] / "noca-remote-desktop"
    loader = SourceFileLoader("noca_remote_desktop", str(script))
    spec = spec_from_loader(loader.name, loader)
    module = module_from_spec(spec)
    loader.exec_module(module)
    module.STATE = tmp_path
    return module


def test_scenarios_cannot_escape_operator_directory(desktop, tmp_path):
    directory = tmp_path / "scenarios"
    directory.mkdir()
    outside = tmp_path / "test-script.sh"
    outside.touch()
    (directory / "outside.sh").symlink_to(outside)

    assert desktop.scenario_args("smoke") == []
    with pytest.raises(ValueError, match="Unknown"):
        desktop.scenario_args("outside")
    with pytest.raises(ValueError, match="Invalid"):
        desktop.scenario_args("../test-script")

    scenario = directory / "demo.sh"
    scenario.touch()
    assert desktop.scenario_args("demo") == ["--guest-script", str(scenario)]


def test_capture_id_retrieves_the_same_result_until_expiry(desktop):
    capture_id = "a" * 32
    job = desktop.job_dir(capture_id)
    job.mkdir(parents=True)

    assert desktop.get_capture(capture_id)["status"] == "pending"
    image = b"\x89PNG\r\n\x1a\n"
    (job / "capture.png").write_bytes(image)
    for _ in range(2):
        response = desktop.get_capture(capture_id)
        assert response["status"] == "ready"
        assert base64.b64decode(response["png_base64"]) == image

    expired = time.time() - desktop.RETENTION_SECONDS - 1
    os.utime(job, (expired, expired))
    with pytest.raises(ValueError, match="expired"):
        desktop.get_capture(capture_id)
    with pytest.raises(ValueError, match="Invalid"):
        desktop.get_capture("../" + capture_id)
