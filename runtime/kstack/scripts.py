"""Only pinned local scripts and fixed commands, never argv from a report."""

import subprocess
import sys
import tempfile
from pathlib import Path

from kstack_core.package import decode, encode, require, sha


def execute(pkg, state, step):
    script_id = step["id"]
    revision = state["revision"]
    timeout = int(state["limits"]["timeout_seconds"])
    spec = state["spec"]
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)

        def put(name, data):
            path = root / name
            path.write_bytes(data)
            return str(path)

        argv = [sys.executable, "-I", put("approved.py", pkg.files[step["run"]])]
        if script_id == "syntax":
            # Compile to an AST in isolation without importing or executing the candidate.
            checker = """import ast,sys,pathlib
files=[p for p in pathlib.Path(sys.argv[1]).rglob('*.py') if not any(
    s in {'.git','.kstack','.venv','.pytest_cache','.ruff_cache','__pycache__'}
    or s.endswith('.egg-info') for s in p.relative_to(sys.argv[1]).parts)]
if not files: raise SystemExit(4)
for p in files: ast.parse(p.read_bytes(),filename=p.name)
"""
            argv += [
                "--timeout",
                str(timeout),
                revision,
                "syntax",
                "syntax/" + revision,
                "--",
                sys.executable,
                "-I",
                "-c",
                checker,
                state["candidate"],
            ]
            if spec.get("language") == "typescript":
                from .project import syntax

                argv[-5:] = syntax(Path(state["candidate"]), Path(spec["project"]))
        elif script_id == "performance":
            argv += [
                put("budget.json", encode(spec["budget"])),
                put("series.json", encode(state.get("measurements"))),
                revision,
            ]
        else:
            require(script_id == "gate", "unknown script binding")
            argv += [
                put("contract.json", encode(spec["contract"])),
                put("report.json", encode(state["report"])),
                revision,
            ]
        try:
            p = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                cwd=root,
                capture_output=True,
                timeout=timeout + 2 if script_id == "syntax" else timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("script timeout") from exc
        result = decode(p.stdout)
        if script_id == "gate":
            require(
                {"ACCEPT": 0, "REPAIR": 1, "BLOCKED": 2, "STOP": 3}.get(
                    result.get("action")
                )
                == p.returncode,
                "invalid gate output",
            )
        else:
            row = result[script_id]
            require(
                p.returncode == (2 if row["exit"] is None else int(row["exit"] != 0))
                and row["revision"] == revision,
                "check did not match exit or revision",
            )
        return {
            "exit": p.returncode,
            "output": result,
            "diagnostics_sha256": sha(p.stderr),
        }
