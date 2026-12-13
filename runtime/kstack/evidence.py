"""Keep the full report private. Replay only the redacted projection."""

import platform
from pathlib import Path

from kstack_core.package import encode, read, require, sha

from schemas.migrate_legacy import migrate_report
from schemas.validate import validate


def checked(kind, value):
    errors = validate(kind, value)
    if errors:
        raise ValueError(errors[0].message)
    return value


def report(s):
    # Raw logs and user comments stay in the local database.
    raw = {
        **s["report"],
        "check": {k: dict(v) for k, v in s["report"]["check"].items()},
    }
    for key in s["spec"]["contract"]["checks"]:
        item = raw["check"].setdefault(key, {"revision": s["revision"], "exit": None})
        if not item.get("evidence"):
            item.update(exit=None, evidence="missing:" + key)
    for section in ("dimension", "criterion"):
        raw[section] = dict(raw.get(section, {}))
    for key in s["spec"]["contract"]["criteria"]:
        raw["criterion"].setdefault(
            key,
            {
                "revision": s["revision"],
                "status": "UNKNOWN",
                "evidence": "missing:" + key,
            },
        )
    doc = migrate_report(s["spec"]["contract"], raw)
    doc["base"] = s["spec"]["base"]
    doc["run"].update(
        run_id="run-" + sha(s["id"].encode()),
        simulation=s["spec"].get("simulation", False),
        version=s["version"],
        step_id=s["events"][-1]["request"]["step"],
    )
    if s["status"] == "ACCEPT":
        doc["verdict"] = "PASS"
    elif doc["verdict"] == "PASS":
        doc["verdict"] = "INCOMPLETE"
    return checked("verification-report", doc)


def export(s, directory):
    require(s["status"] in ("STOP", "BLOCKED", "ACCEPT", "REPAIR"), "run pending")
    doc = report(s)
    requests = []
    calls = []
    fixtures = []
    for event in s["events"]:
        req = event["request"]
        answer = event["response"]
        request = {
            "tool": req["step"],
            "args": {
                "kind": req["kind"],
                "attempt": req["attempt"],
                "revision": req["revision"],
                "request_hash": sha(encode(req)),
            },
        }
        response = {"evidence_hash": sha(encode(answer)), "exit": answer.get("exit")}
        requests.append(request)
        fixtures.append({"request": request, "response": response})
        calls.append(
            {
                "step_id": req["step"],
                "kind": req["kind"],
                "status": "error"
                if answer.get("error")
                or answer.get("exit")
                or answer.get("permitted") is False
                else "ok",
                "request_sha256": sha(encode(request)),
                "response_sha256": sha(encode(response)),
            }
        )
    prefix = "simulation/" if s["spec"].get("simulation") else ""
    outcome = {
        "verdict": "BLOCKED" if s["status"] == "BLOCKED" else doc["verdict"],
        "summary": prefix + s["status"],
    }
    contract = {"name": "kverify", "version": s["version"], "digest": s["digest"]}
    capsule = {
        "kind": "capsule",
        "schema_version": 1,
        "run_id": doc["run"]["run_id"],
        "revision": s["revision"],
        "package_version": s["version"],
        "created_at": s["created"],
        "anonymized": True,
        "environment": {"os": platform.system(), "python": platform.python_version()},
        "contract": contract,
        "calls": calls,
        "outcome": outcome,
        "replay": {"execute_tools": False},
    }
    checked("capsule", capsule)
    trace = {
        "version": 1,
        "run": capsule["run_id"],
        "revision": s["revision"],
        "versions": {"kverify": s["version"]},
        "environment": platform.system(),
        "contract": contract,
        "calls": fixtures,
        "outcome": outcome,
    }
    docs = {
        "verification-report.v1.json": doc,
        "capsule.v1.json": capsule,
        "trace.json": trace,
        "requests.json": requests,
    }
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, obj in docs.items():
        (directory / name).write_bytes(encode(obj))
    return {
        "digest": seal(directory),
        "trace_digest": sha(encode(trace)),
        "outcome": outcome,
    }


def seal(directory):
    return sha(
        encode(
            {
                name: sha((directory / name).read_bytes())
                for name in [
                    "verification-report.v1.json",
                    "capsule.v1.json",
                    "trace.json",
                    "requests.json",
                ]
            }
        )
    )


def replay(directory, digest):
    require(seal(directory) == digest, "evidence digest mismatch")
    capsule = checked("capsule", read(directory / "capsule.v1.json"))
    doc = checked(
        "verification-report", read(directory / "verification-report.v1.json")
    )
    trace = read(directory / "trace.json")
    requests = read(directory / "requests.json")
    require(
        trace["outcome"] == capsule["outcome"]
        and doc["run"].get("simulation", False)
        == trace["outcome"]["summary"].startswith("simulation/")
        and trace["contract"] == capsule["contract"]
        and doc["revision"] == trace["revision"] == capsule["revision"]
        and doc["run"]["run_id"] == trace["run"] == capsule["run_id"],
        "inconsistent trace",
    )
    for call, request, fixture in zip(
        capsule["calls"], requests, trace["calls"], strict=True
    ):
        require(
            request == fixture["request"]
            and call["request_sha256"] == sha(encode(request))
            and call["response_sha256"] == sha(encode(fixture["response"])),
            "fixture mismatch",
        )
    return {"outcome": trace["outcome"], "calls": len(requests), "executed": 0}
