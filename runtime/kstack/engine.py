"""Durable transitions for the reviewed, local kverify workflow."""

import secrets
from datetime import UTC, datetime
from pathlib import Path

from kstack_core.package import encode, load, require, sha

import schemas

from .trust import DIGEST

DIMENSIONS = (
    "correctness",
    "completeness",
    "maintainability",
    "simplicity",
    "verification",
    "scope",
)

KINDS = [
    ("syntax", "script", "kverify/scripts/check.py", None),
    ("collect", "tool", "checks.read", None),
    ("performance", "script", "kperf/scripts/budget.py", "performance.required"),
    ("review", "agent", "review.independent", "review.enabled"),
    ("gate", "script", "kverify/scripts/gate.py", None),
    ("approval", "human", None, "gate.accepted and approval.required"),
]


def package(root):
    pkg = load(root, Path(schemas.__file__).parent)
    require(pkg.digest == DIGEST, "unapproved package graph")
    outline = [
        (s["id"], s["type"], s.get("run", s.get("capability")), s.get("when"))
        for s in pkg.plan["steps"]
    ]
    require(
        outline == KINDS
        and pkg.plan["limits"]["stop_on_no_progress"]
        and pkg.plan["limits"]["max_repairs"] == 2,
        "unsupported local workflow",
    )
    return pkg


def revision(candidate):
    root = Path(candidate)
    require(root.is_dir(), "missing candidate directory")
    files = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if any(
            part
            in {
                ".git",
                ".venv",
                ".kstack",
                ".pytest_cache",
                ".ruff_cache",
                "__pycache__",
            }
            or part.endswith(".egg-info")
            for part in rel.parts
        ):
            continue
        require(not p.is_symlink() and p.resolve() == p, "unsupported candidate link")
        if p.is_file():
            files[rel.as_posix()] = sha(p.read_bytes())
    require(files, "empty candidate")
    return sha(encode(files))


def remaining(s):
    if s["status"] == "STOP":
        return 0
    return s["limits"]["max_repairs"] - s["repairs"]


def stop_repairs(s, reason):
    # Keep the script's original output in the event log.
    s.update(
        status="STOP",
        reason=reason,
        gate={**s["gate"], "action": "STOP", "repairs_left": 0},
    )


def start(db, run, pkg, candidate, spec):
    candidate = str(Path(candidate).resolve())
    require(isinstance(run, str) and run.strip(), "empty run id")
    contract = spec["contract"]
    require(
        spec.get("language", "python") in ("python", "typescript"), "unknown language"
    )
    if spec.get("language") == "typescript":
        require(
            Path(spec["project"]).is_absolute(), "absolute trusted project required"
        )
    from jsonschema import Draft202012Validator

    from schemas.validate import load_schema

    schema = load_schema("verification-report")["properties"]["contract"]
    require(Draft202012Validator(schema).is_valid(contract), "invalid contract")
    for field in ("criteria", "checks"):
        ids = contract[field]
        require(
            len(set(ids)) == len(ids) and all(k.strip() for k in ids),
            "invalid requirement IDs",
        )
    checks = contract["checks"]
    require(
        "syntax" in checks
        and isinstance(spec["approval"], bool)
        and isinstance(spec.get("simulation", False), bool),
        "missing workflow inputs",
    )
    require(
        "performance" in checks if "budget" in spec else "performance" not in checks,
        "budget and required check disagree",
    )
    if "budget" in spec:
        require(spec["budget"]["check"] == "performance", "invalid budget id")
    require(isinstance(spec["base"], str) and spec["base"].strip(), "missing base")
    rev = revision(candidate)
    state = {
        "id": run,
        "status": "READY",
        "digest": pkg.digest,
        "version": pkg.plan["package_version"],
        "revision": rev,
        "candidate": candidate,
        "spec": spec,
        "limits": pkg.plan["limits"],
        "repairs": 0,
        "events": [],
        "attempts": [],
        "prior_failures": None,
        "created": datetime.now(UTC).isoformat(),
    }
    reset(state)
    db.start(state)
    return advance(db, run, pkg)


def reset(s):
    s.update(
        status="READY",
        index=0,
        request=None,
        gate=None,
        reason=None,
        report={
            "revision": s["revision"],
            "repairs": s["repairs"],
            "risk": s["spec"]["contract"]["risk"],
            "check": {},
            "reviews": [],
        },
    )


def current(s, pkg):
    require(s["digest"] == pkg.digest == DIGEST, "package changed since start")
    require(s["revision"] == revision(s["candidate"]), "candidate changed")


def enabled(s, step):
    contract = s["spec"]["contract"]
    if step["id"] == "performance":
        return "budget" in s["spec"]
    if step["id"] == "review":
        return (
            contract.get("policy", "preferred") != "off"
            or s["report"]["risk"] == "high"
            or contract["risk"] == "high"
        )
    if step["id"] == "approval":
        return s["spec"]["approval"] and s["gate"]["action"] == "ACCEPT"
    return True


def request(s, step):
    return {
        "run": s["id"],
        "step": step["id"],
        "kind": step["type"],
        "revision": s["revision"],
        "digest": s["digest"],
        "version": s["version"],
        "attempt": s["repairs"],
        "stage": "implementation",
        "token": secrets.token_hex(16),
        "capability": step.get("capability", step.get("run", "accept-change")),
    }


def record(s, req, result):
    s["events"].append({"request": req, "response": result})
    s["request"] = None
    s["index"] += 1


def stop(s, why):
    s.update(status="BLOCKED", reason=why, request=None)


def advance(db, run, pkg):
    from .scripts import execute

    steps = pkg.plan["steps"]
    while True:
        with db.change(run) as s:
            if s["status"] != "READY":
                return s
            current(s, pkg)
            while s["index"] < len(steps) and not enabled(s, steps[s["index"]]):
                s["index"] += 1
            if s["index"] == len(steps):
                require(s["gate"]["action"] == "ACCEPT", "missing gate")
                s["status"] = "ACCEPT"
                return s
            step = steps[s["index"]]
            req = request(s, step)
            s["request"] = req
            if step["type"] != "script":
                s["status"] = "WAITING"
                return s
            # Commit the claim BEFORE running a script. An interrupted action
            # stays uncertain and must never be relaunched on resume.
            s["status"] = "EXECUTING"

        try:
            result = execute(pkg, s, step)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            with db.change(run) as s:
                record(s, req, {"error": str(exc)})
                stop(s, "missing script evidence")
                return s
        with db.change(run) as s:
            require(s["request"] == req and s["status"] == "EXECUTING", "claim lost")
            record(s, req, result)
            try:
                current(s, pkg)
            except (ValueError, OSError) as exc:
                stop(s, str(exc))
                return s
            s["status"] = "READY"
            if step["id"] == "gate":
                s["gate"] = result["output"]
                action = s["gate"]["action"]
                if action == "REPAIR":
                    failures = set(s["gate"]["failed"])
                    prior = s["prior_failures"]
                    if not remaining(s) or (
                        prior is not None and not failures < set(prior)
                    ):
                        stop_repairs(
                            s, "no measurable progress or repair limit reached"
                        )
                        return s
                    s["prior_failures"] = sorted(failures)
                if action != "ACCEPT":
                    s["status"] = action
                    return s
            else:
                s["report"]["check"].update(result["output"])


def resume(db, run, pkg, reply):
    with db.change(run) as s:
        current(s, pkg)
        require(s["status"] == "WAITING", "no outstanding response")
        req = s["request"]
        require(encode(reply["request"]) == encode(req), "stale or foreign response")
        result = reply["result"]
        require(isinstance(result, dict), "invalid result")
        record(s, req, result)
        if result.get("permitted") is not True:
            stop(s, "operation unavailable or denied")
            return s
        report = s["report"]
        if req["kind"] == "tool":
            require(result.get("risk") in ("low", "standard", "high"), "invalid risk")
            for section, allowed in (
                ("criterion", s["spec"]["contract"]["criteria"]),
                ("dimension", DIMENSIONS),
            ):
                rows = result[section]
                require(
                    isinstance(rows, dict) and set(rows).issubset(allowed),
                    "unexpected evidence",
                )
                for row in rows.values():
                    require(row.get("revision") == s["revision"], "stale evidence")
                    require(
                        row.get("status") in ("PASS", "FAIL", "UNKNOWN", "WARN"),
                        "invalid status",
                    )
            require(isinstance(result.get("checks", {}), dict), "invalid checks")
            for key, entry in result.get("checks", {}).items():
                require(
                    key in s["spec"]["contract"]["checks"]
                    and key not in ("syntax", "performance")
                    and entry.get("revision") == s["revision"],
                    "unexpected check",
                )
                report["check"][key] = entry
            report.update(
                criterion=result["criterion"],
                dimension=result["dimension"],
                risk=result["risk"],
            )
            if "budget" in s["spec"]:
                s["measurements"] = result.get("measurements")
        elif req["kind"] == "agent":
            reviews = result["reviews"]
            require(
                isinstance(reviews, list)
                and all(r.get("revision") == s["revision"] for r in reviews),
                "stale review",
            )
            require(
                s["spec"].get("simulation")
                or not any(
                    r["provider"].casefold().startswith("fixture-") for r in reviews
                ),
                "fixture reviews only allowed in simulations",
            )
            report["reviews"] = reviews
            if "ratings" in result:
                # Only fill deferred judgments. Never replace a recorded finding.
                for section, keys in (
                    ("criterion", s["spec"]["contract"]["criteria"]),
                    ("dimension", DIMENSIONS),
                ):
                    for key in keys:
                        if key in report[section]:
                            continue
                        row = result["ratings"][key]
                        require(
                            row["status"] in ("PASS", "FAIL", "UNKNOWN")
                            and isinstance(row["evidence"], str)
                            and row["evidence"].strip(),
                            "invalid review rating",
                        )
                        report[section][key] = {
                            "revision": s["revision"],
                            "status": row["status"],
                            "evidence": row["evidence"],
                        }
        else:
            if (
                result.get("decision") != "accept"
                or not isinstance(result.get("evidence"), str)
                or not result["evidence"].strip()
            ):
                stop(s, "implementation approval missing")
                return s
        s["status"] = "READY"
    return advance(db, run, pkg)


def repair(db, run, pkg):
    with db.change(run) as s:
        require(
            s["status"] == "REPAIR" and remaining(s) > 0 and pkg.digest == s["digest"],
            "repair not authorized",
        )
        rev = revision(s["candidate"])
        if rev == s["revision"] or rev in [item["revision"] for item in s["attempts"]]:
            stop_repairs(s, "no new candidate")
            return s
        s["attempts"].append({k: s[k] for k in ("revision", "report", "gate")})
        s["revision"] = rev
        s["repairs"] += 1
        reset(s)
    return advance(db, run, pkg)
