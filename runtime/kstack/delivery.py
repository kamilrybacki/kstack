"""Apply a reviewed patch only to the exact baseline, then verify the checkout."""

import difflib
import json
import re
import subprocess
from pathlib import Path

from kstack_core.package import encode, require

from .engine import revision
from .project import TOOLS


def filters(project, values):
    require(isinstance(values, list) and values, "integration filters required")
    for p in values:
        path = project / p
        require(
            re.fullmatch(r"src/[a-zA-Z0-9_./-]+", p)
            and ".." not in p
            and path.resolve() == path
            and path.exists(),
            "invalid integration filter",
        )
    return values


def run_tests(project, values, out):
    values = filters(project, values)
    cmd = [
        "node",
        project / "node_modules" / TOOLS["vitest"],
        "run",
        "--maxWorkers=2",
        "--reporter=json",
        *values,
    ]
    with (
        (out / "vitest.json").open("xb") as log,
        (out / "vitest.stderr").open("xb") as err,
    ):
        result = subprocess.run(
            cmd, cwd=project, stdout=log, stderr=err, timeout=300, check=False
        )
    report = json.loads((out / "vitest.json").read_bytes())
    suites = report["testResults"]
    for p in values:
        selected = [
            t for t in suites if Path(t["name"]).resolve().is_relative_to(project / p)
        ]
        require(
            any(
                a["status"] == "passed" for t in selected for a in t["assertionResults"]
            ),
            "missing passing tests: " + p,
        )
    require(
        result.returncode == 0 and report["success"] and report["numFailedTests"] == 0,
        "integration failed",
    )
    return {"passed": report["numPassedTests"], "files": len(suites)}


def patch_for(p, a, b):
    return b"".join(
        difflib.diff_bytes(
            difflib.unified_diff,
            a.splitlines(True),
            b.splitlines(True),
            ("a/" + p).encode(),
            ("b/" + p).encode(),
        )
    )


def matches(project, p, content):
    target = project / p
    return (
        target.resolve() == target
        and target.is_file()
        and target.read_bytes() == content
    )


def apply_patch(project, patch, reverse=False):
    result = subprocess.run(
        ["git", "apply", *(["--reverse"] if reverse else []), "-"],
        input=patch,
        cwd=project,
        capture_output=True,
        check=False,
    )
    require(
        result.returncode == 0,
        "git apply failed: " + result.stderr.decode(errors="replace")[-260:],
    )


def deliver(project, out, paths, values, state, initial):
    require(
        state["status"] == "ACCEPT"
        and state["gate"]["cross_provider_pass"] is True
        and state["spec"]["simulation"] is False,
        "no live approval",
    )
    base, cand = out / "base", out / "candidate"
    require(
        revision(base) == initial and revision(cand) == state["revision"],
        "snapshot drift",
    )
    old = {p: (base / p).read_bytes() for p in paths}
    new = {p: (cand / p).read_bytes() for p in paths}
    changes = {p: patch_for(p, old[p], new[p]) for p in paths if old[p] != new[p]}
    require(changes, "empty change")
    patch = b"".join(changes.values())
    (out / "change.patch").write_bytes(patch)
    result = {
        "revision": state["revision"],
        "files": list(changes),
        "status": "BLOCKED",
        "applied": False,
    }
    applied = False
    try:
        filters(project, values)
        require(
            all(matches(project, p, old[p]) for p in paths),
            "project changed since snapshot",
        )
        with (out / "apply.claim").open("xb") as f:
            f.write(encode(result))
        apply_patch(project, patch)
        applied = True
        require(all(matches(project, p, new[p]) for p in paths), "applied bytes differ")
        stats = run_tests(project, values, out)
        require(
            all(matches(project, p, new[p]) for p in paths),
            "project changed during integration",
        )
        result.update(status="ACCEPT", applied=True, integration=stats)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as err:
        result["error"] = str(err)
        if applied:
            conflicts = []
            for p, delta in changes.items():
                try:
                    if matches(project, p, new[p]):
                        apply_patch(project, delta, True)
                    if not matches(project, p, old[p]):
                        conflicts.append(p)
                except (OSError, ValueError):
                    conflicts.append(p)
            result.update(
                rollback=not conflicts,
                conflicts=conflicts,
                applied=None if conflicts else False,
            )
    (out / "delivery.json").write_bytes(encode(result))
    return result
