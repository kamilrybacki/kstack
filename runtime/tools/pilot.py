"""Local deterministic adapter pilot. Run with uv run python tools/pilot.py DIR."""

import argparse
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

from kstack_core.package import encode, read, require, sha
from kstack_core.store import Store

from kstack import adapter, engine

ROOT = Path(__file__).resolve().parents[1]


def invoke(args, expected=0):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=60, check=False)
    require(
        p.returncode == expected, (p.stdout + p.stderr)[-600:].decode(errors="replace")
    )
    return json.loads(p.stdout)


def measure(fn):
    def series(count):
        start = time.perf_counter_ns()
        for _ in range(count):
            fn()
        return (time.perf_counter_ns() - start) / 1e6 / count

    return {"first_ms": series(1), "samples": [series(10) for _ in range(7)]}


def trial(out, key, case):
    path = out / key
    path.mkdir()

    def save(name, obj):
        f = path / name
        f.write_bytes(encode(obj))
        return f

    def cli(*args, code=0):
        return invoke(
            [
                sys.executable,
                "-c",
                "from kstack.cli import main; raise SystemExit(main())",
                "--db",
                path / "ledger.db",
                *args,
            ],
            code,
        )

    spec = save("contract.json", adapter.spec())
    s = cli("start", key, ROOT / "kstack", spec)
    require(
        s["simulation"] and s["status"] == "WAITING", "expected a synthetic handoff"
    )
    if case == "pass":
        bad = adapter.response({**s["request"], "revision": "previous"})
        rejected = cli("resume", key, save("old.json", bad), code=2)
        require(
            rejected["status"] == "REJECTED" and cli("status", key) == s,
            "stale reply consumed",
        )
    actions = []
    while s["status"] == "WAITING":
        request = s["request"]
        actions.append(request["step"])
        require(len(actions) <= 3, "repeated step")
        reply = save(request["step"] + ".json", adapter.response(request, case))
        s = cli(
            "resume",
            key,
            reply,
            code=2 if case == "unknown" and request["step"] == "review" else 0,
        )
    require(
        s["status"] == ("ACCEPT" if case == "pass" else "BLOCKED"), "unexpected gate"
    )
    require(
        cli("status", key, code=2 if s["status"] == "BLOCKED" else 0) == s,
        "restart mismatch",
    )
    bundle = path / "bundle"
    receipt = cli("export", key, bundle)
    save("receipt.json", receipt)
    replay = cli("replay", bundle, receipt["digest"])
    require(
        replay["outcome"] == receipt["outcome"] and replay["executed"] == 0,
        "replay mismatch",
    )
    check = invoke(
        [
            sys.executable,
            ROOT / "skills/kreplay/scripts/capsule.py",
            "replay",
            bundle / "trace.json",
            receipt["trace_digest"],
            bundle / "requests.json",
        ]
    )
    require(check["outcome"] == receipt["outcome"], "kreplay mismatch")
    trace = bundle / "trace.json"
    original = trace.read_bytes()
    try:
        trace.write_bytes(original + b" ")
        bad = cli("replay", bundle, receipt["digest"], code=2)
        require("digest mismatch" in bad["error"], "changed trace was accepted")
    finally:
        trace.write_bytes(original)
    return {
        "status": s["status"],
        "gate": s["gate"]["action"],
        "replay": check["outcome"],
        "steps": actions,
        "digest": receipt["digest"],
        "revision": s["revision"],
        "tamper": "rejected",
    }


def sample(out):
    db = Store(out / "timing.db")
    engine.start(db, "measure", engine.package(ROOT), ROOT / "kstack", adapter.spec())
    # New process and imports measured separately from in-process calls.
    before = time.perf_counter_ns()
    invoke(
        [
            sys.executable,
            "-c",
            "from kstack.cli import main; raise SystemExit(main())",
            "plan",
        ]
    )
    cold = (time.perf_counter_ns() - before) / 1e6
    data = {
        "revision": engine.revision(ROOT / "kstack"),
        "environment": platform.system() + "-" + platform.python_version(),
        "cold_cli_ms": cold,
        "plan": measure(lambda: engine.package(ROOT)),
        "status": measure(lambda: Store(db.path).get("measure")),
    }
    (out / "samples.json").write_bytes(encode(data))
    return data


def compare(out, base, after):
    results = {}
    for op in ("plan", "status"):

        def group(data, op=op):
            return {
                "revision": data["revision"],
                "workload": op,
                "environment": data["environment"],
                "metric": "duration",
                "unit": "ms",
                "correct": True,
                "evidence": sha(encode(data)),
                "samples": data[op]["samples"],
            }

        policy = {
            "check": op,
            "baseline": base["revision"],
            "workload": op,
            "environment": base["environment"],
            "metric": "duration",
            "unit": "ms",
            "direction": "lower",
            "min_runs": 7,
            "max_spread_pct": 100,
            "limit": 100,
        }
        budget = out / (op + ".budget.json")
        budget.write_bytes(encode(policy))
        series = out / (op + ".series.json")
        series.write_bytes(encode({"baseline": group(base), "candidate": group(after)}))
        results[op] = invoke(
            [
                sys.executable,
                ROOT / "skills/kperf/scripts/budget.py",
                budget,
                series,
                after["revision"],
            ]
        )
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    timing = sample(out)
    results = {"timing": timing, "simulation": True, "trials": {}}
    batch = {"pass": [], "unknown": []}
    for i in range(2):
        for case, trials in batch.items():
            key = f"{case}-{i}"
            results["trials"][key] = trial(out, key, case)
            trials.append("PASS")
    (out / "batch.json").write_bytes(encode(batch))
    if args.baseline:
        base = args.baseline.resolve()
        results["performance"] = compare(out, read(base / "samples.json"), timing)
        suite = out / "suite.json"
        suite.write_bytes(
            encode(
                {
                    "evals": [
                        {"id": "pass", "kind": "capability"},
                        {"id": "unknown", "kind": "regression"},
                    ]
                }
            )
        )
        results["benchmark"] = invoke(
            [
                sys.executable,
                ROOT / "skills/kbenchmark/scripts/compare.py",
                suite,
                base / "batch.json",
                out / "batch.json",
                "--k",
                "2",
            ]
        )
    (out / "results.json").write_bytes(encode(results))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
