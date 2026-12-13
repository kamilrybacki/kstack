import subprocess
from unittest.mock import patch

import pytest

from kstack.delivery import deliver, filters
from kstack.engine import revision


@pytest.fixture
def job(tmp_path):
    root = tmp_path / "repo"
    out = tmp_path / "run"
    files = ["src/a.ts", "src/b.ts", "src/a.test.ts"]
    for folder in (root, out / "base", out / "candidate"):
        (folder / "src").mkdir(parents=True)
        for f in files:
            (folder / f).write_bytes(
                b"new\n" if folder.name == "candidate" else b"old\n"
            )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=root, check=True)
    state = {
        "status": "ACCEPT",
        "spec": {"simulation": False},
        "gate": {"cross_provider_pass": True},
        "revision": revision(out / "candidate"),
    }
    return root, out, files, ["src/a.test.ts"], state, revision(out / "base")


def test_apply(job):
    with patch("kstack.delivery.run_tests", return_value={"passed": 5}):
        assert deliver(*job)["status"] == "ACCEPT"
    assert all((job[0] / p).read_bytes() == b"new\n" for p in job[2])


def test_rollback(job):
    with patch(
        "kstack.delivery.run_tests", side_effect=subprocess.TimeoutExpired("vitest", 10)
    ):
        assert deliver(*job)["rollback"]
    assert all((job[0] / p).read_bytes() == b"old\n" for p in job[2])


def test_external_edits(job):
    other = job[0] / "src/b.ts"

    def change(*args):
        other.write_bytes(b"mine\n")
        raise ValueError("failed")

    with patch("kstack.delivery.run_tests", side_effect=change):
        result = deliver(*job)
    assert result["conflicts"] == ["src/b.ts"]
    assert other.read_bytes() == b"mine\n"
    assert (job[0] / "src/a.ts").read_bytes() == b"old\n"


def test_project_drift(job):
    (job[0] / "src/b.ts").write_bytes(b"mine\n")
    assert deliver(*job)["status"] == "BLOCKED"
    assert (job[0] / "src/a.ts").read_bytes() == b"old\n"


def test_candidate_drift(job):
    (job[1] / "candidate/src/a.ts").write_bytes(b"after approval\n")
    with pytest.raises(ValueError, match="drift"):
        deliver(*job)


def test_no_simulation(job):
    job[4]["spec"]["simulation"] = True
    with pytest.raises(ValueError, match="approval"):
        deliver(*job)


@pytest.mark.parametrize("values", [[], ["--watch"], ["src/../other"]])
def test_bad_filter(job, values):
    with pytest.raises(ValueError):
        filters(job[0], values)
