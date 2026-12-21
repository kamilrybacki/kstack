"""Offline decision gate for kverify. Never executes input as commands."""
import argparse
import json
from pathlib import Path

DIMENSIONS = ("correctness", "completeness", "maintainability", "simplicity",
              "verification", "scope")
RISKS = ("low", "standard", "high")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def string(value):
    return isinstance(value, str) and bool(value.strip())


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def identity(actor):
    values = (actor["provider"], actor["model"])
    require(all(string(v) and v.strip().casefold() not in ("unknown", "n/a", "?")
                for v in values), "invalid identity")
    return tuple(v.casefold().strip() for v in values)


def coverage_map(contract):
    """Optional criterion -> deterministic check IDs. Absent means no coverage."""
    coverage = contract.get("coverage", {})
    require(isinstance(coverage, dict), "invalid coverage")
    for criterion, checks in coverage.items():
        require(criterion in contract["criteria"], "coverage for unknown criterion")
        require(isinstance(checks, list) and checks and all(c in contract["checks"] for c in checks)
                and len(set(checks)) == len(checks), "invalid coverage checks")
    return coverage


def discriminates(item, revision):
    """A check only proves a criterion if it was seen failing on a defective revision."""
    proof = item.get("discriminates") if isinstance(item, dict) else None
    return (item.get("revision") == revision and isinstance(proof, dict)
            and type(proof.get("mutant_exit")) is int and proof["mutant_exit"] != 0
            and string(proof.get("evidence")))


def evaluate(contract, report, revision):
    require(string(revision), "missing current revision")
    for key in ("criteria", "checks"):
        ids = contract[key]
        require(isinstance(ids, list) and ids and all(map(string, ids))
                and len(set(ids)) == len(ids), "invalid " + key)
    author = identity(contract["author"])
    policy = contract.get("policy", "preferred")
    require(policy in ("preferred", "required", "off"), "invalid policy")
    risk = RISKS[max(RISKS.index(contract["risk"]), RISKS.index(report["risk"]))]
    if risk == "high":
        policy = "required"
    repairs = report["repairs"]
    require(type(repairs) is int and 0 <= repairs <= 2, "invalid repair count")
    require(report["revision"] == revision, "stale report")
    failed, missing, warnings = [], [], []

    def assess(label, item, machine=False):
        if not item or item.get("revision") != revision or not string(item.get("evidence")):
            missing.append(label)
            return
        if machine:
            code = item.get("exit")
            if type(code) is not int:
                missing.append(label)
            elif code != 0:
                failed.append(label)
            return
        status = item.get("status")
        if status == "FAIL":
            failed.append(label)
        elif status == "WARN" and label.startswith("dimension/"):
            warnings.append(label)
        elif status != "PASS":
            missing.append(label)

    covered = set()
    for criterion, check_ids in coverage_map(contract).items():
        weak = [c for c in check_ids if not discriminates(report.get("check", {}).get(c), revision)]
        warnings.extend("check/" + c + " not shown to discriminate" for c in weak)
        if not weak:
            covered.add(criterion)
    judged = [c for c in contract["criteria"] if c not in covered]

    for section, keys in (("check", contract["checks"]), ("criterion", judged),
                          ("dimension", DIMENSIONS)):
        entries = report.get(section, {})
        for key in keys:
            assess(section + "/" + key, entries.get(key), section == "check")

    cross = False
    cross_failure = False
    reviewers = set()
    reviews = report.get("reviews", [])
    require(isinstance(reviews, list), "invalid reviews")
    for i, review in enumerate(reviews):
        if review.get("revision") != revision:
            warnings.append("stale review " + str(i))
            continue
        actor = identity(review)
        distinct = actor[0] != author[0] and actor[1] != author[1]
        if review.get("status") == "FAIL" and not string(review.get("reproducer")):
            # A finding nobody reproduced is a claim: advisory, no repair, no credit.
            warnings.append("review/" + str(i) + " unreproduced")
            continue
        assess("review/" + str(i), review)
        if review.get("independent") is True and distinct and review.get("status") == "FAIL" and string(review.get("evidence")):
            cross_failure = True
        if review.get("independent") is True and review.get("status") == "PASS" and string(review.get("evidence")):
            reviewers.add(actor)
            cross |= distinct
    needs_review = risk == "high" or bool(judged)
    if needs_review and not cross and not cross_failure and policy != "off":
        (missing if policy == "required" else warnings).append("cross-provider review")
    if risk == "high" and len(reviewers) < 2:
        warnings.append("second independent reviewer preferred")
    action = "BLOCKED" if missing else "ACCEPT"
    if failed:
        action = "STOP" if repairs == 2 else "BLOCKED" if missing else "REPAIR"
    return {
        "action": action,
        "risk": risk,
        "policy": policy,
        "failed": failed,
        "missing": missing,
        "warnings": warnings,
        "cross_provider_pass": cross,
        "repairs_left": 2 - repairs,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("contract", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    try:
        contract, report = (json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
                            for p in (args.contract, args.report))
        outcome = evaluate(contract, report, args.revision)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        outcome = {"action": "BLOCKED", "error": str(error)}
    print(json.dumps(outcome, sort_keys=True))
    return {"ACCEPT": 0, "REPAIR": 1, "BLOCKED": 2, "STOP": 3}[outcome["action"]]


if __name__ == "__main__":
    raise SystemExit(main())

