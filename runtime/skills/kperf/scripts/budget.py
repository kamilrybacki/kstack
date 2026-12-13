"""Compare matched run summaries without running profilers or project code."""

import argparse
import json
from decimal import Decimal
from pathlib import Path
from statistics import median


def require(test, reason):
    if not test:
        raise ValueError(reason)


def distinct(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate key")
    return data


def label(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    require(
        type(value) in (int, Decimal)
        and Decimal(value).is_finite()
        and 0 <= value <= 10**30,
        "invalid measurement or threshold",
    )
    return Decimal(value)


def read(path):
    return json.loads(
        path.read_text(encoding="utf-8-sig"),
        object_pairs_hook=distinct,
        parse_float=Decimal,
    )


def measure(budget, data, revision):
    direction = budget["direction"]
    require(direction in ("lower", "higher"), "invalid direction")
    require(
        label(revision)
        and label(budget["baseline"])
        and revision != budget["baseline"],
        "need distinct base and candidate revisions",
    )
    minimum = budget["min_runs"]
    require(type(minimum) is int and minimum >= 2, "need repeated runs")
    spread_limit = number(budget["max_spread_pct"])
    require("limit" in budget or "max_regression_pct" in budget, "missing budget")
    stats = {}
    for key, expected in (("baseline", budget["baseline"]), ("candidate", revision)):
        batch = data[key]
        require(batch["revision"] == expected, "stale " + key)
        for field in ("environment", "workload", "unit", "metric"):
            require(
                label(budget[field]) and batch[field] == budget[field],
                "mismatch: " + field,
            )
        require(
            batch["correct"] is True and label(batch["evidence"]),
            "missing functional evidence",
        )
        runs = batch["samples"]
        require(isinstance(runs, list) and len(runs) >= minimum, "insufficient samples")
        values = list(map(number, runs))
        center = median(values)
        width = max(values) - min(values)
        require(width * 100 <= spread_limit * center, "excessive spread: " + key)
        stats[key] = (
            center,
            width * 100 / center if center else Decimal(0),
            len(values),
        )

    base, before_spread, n = stats["baseline"]
    current, after_spread, m = stats["candidate"]
    require(n == m, "unbalanced batches")
    sign = 1 if direction == "lower" else -1
    delta = (current - base) * sign
    breach = original = False
    if "limit" in budget:
        absolute = number(budget["limit"])
        original = (base - absolute) * sign > 0
        breach = (current - absolute) * sign > 0
    relative = False
    if "max_regression_pct" in budget:
        require(base > 0, "undefined relative change from zero")
        relative = delta * 100 > number(budget["max_regression_pct"]) * base
    return {
        "revision": revision,
        "evidence": data["candidate"]["evidence"],
        "baseline_evidence": data["baseline"]["evidence"],
        "unit": budget["unit"],
        "metric": budget["metric"],
        "runs_per_variant": n,
        "baseline": float(base),
        "candidate": float(current),
        "delta": float(current - base),
        "spread_pct": [float(before_spread), float(after_spread)],
        "regression_pct": float(delta * 100 / base) if base else None,
        "baseline_breach": original,
        "absolute_breach": breach,
        "relative_breach": relative,
        "status": "FAIL" if breach or relative else "PASS",
        "exit": int(breach or relative),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("budget", type=Path)
    parser.add_argument("measurements", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    errors = (OSError, KeyError, ValueError, TypeError, ArithmeticError, RecursionError)
    try:
        budget = read(args.budget)
        key = budget["check"]
        require(label(key), "missing check ID")
    except errors as exc:
        parser.error(str(exc))
    try:
        result = measure(budget, read(args.measurements), args.revision)
        output = json.dumps({key: result}, allow_nan=False, sort_keys=True)
    except errors as exc:
        result = {
            "revision": args.revision,
            "status": "UNKNOWN",
            "exit": None,
            "evidence": None,
            "reason": str(exc),
        }
        output = json.dumps({key: result}, sort_keys=True)
    print(output)
    return 2 if result["exit"] is None else result["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
