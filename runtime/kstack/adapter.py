"""Synthetic replies for the offline acceptance pilot. Never run on a live job."""

from kstack_core.package import require

from .engine import DIMENSIONS


def spec(approval=True):
    return {
        "base": "pilot-baseline",
        "approval": approval,
        "simulation": True,
        "contract": {
            "author": {"provider": "fixture-a", "model": "author"},
            "criteria": ["AC1"],
            "risk": "standard",
            "policy": "required",
            "checks": ["syntax", "performance"],
        },
        "budget": {
            "check": "performance",
            "baseline": "pilot-baseline",
            "workload": "local-plan",
            "environment": "fixture",
            "metric": "duration",
            "unit": "ms",
            "direction": "lower",
            "min_runs": 5,
            "max_spread_pct": 20,
            "limit": 100,
        },
    }


def response(req, case="pass"):
    rev = req["revision"]
    result = {"permitted": case != "denied"}

    def evidence(label):
        return {"revision": rev, "evidence": "synthetic/" + label, "status": "PASS"}

    def series(r, values):
        return {
            "revision": r,
            "workload": "local-plan",
            "environment": "fixture",
            "metric": "duration",
            "unit": "ms",
            "correct": True,
            "evidence": "synthetic/timing",
            "samples": values,
        }

    if req["kind"] == "tool":
        values = {"fail": [120] * 5, "unknown": [12], "pass": [11, 12, 11, 12, 11]}.get(
            case, [11] * 5
        )
        result.update(
            risk="standard",
            criterion={"AC1": evidence("AC1")},
            dimension={k: evidence(k) for k in DIMENSIONS},
            measurements={
                "baseline": series("pilot-baseline", [11] * 5),
                "candidate": series(rev, values),
            },
        )
    elif req["kind"] == "agent":
        review = dict(
            provider="fixture-b", model="critic", independent=True, **evidence("review")
        )
        result["reviews"] = [] if case == "missing" else [review]
    else:
        require(req["kind"] == "human", "not a harness action")
        result.update(decision="accept", evidence="synthetic/approval")
    return {"request": req, "result": result}
