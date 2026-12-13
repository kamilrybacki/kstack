"""Observed pass rates for fixed-size, ordered batches of independent trials."""
import argparse
import json
from pathlib import Path


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def score(suite, results, k):
    cases = suite["evals"]
    if k < 1 or not isinstance(cases, list) or not cases or not isinstance(results, dict):
        raise ValueError("expected positive k, nonempty evals and a result object")
    groups = {}
    seen = set()
    for case in cases:
        key, kind = case["id"], case["kind"]
        if type(key) not in (int, str) or not str(key).strip() or str(key) in seen:
            raise ValueError("invalid or duplicate case ID")
        key = str(key)
        seen.add(key)
        if kind not in ("capability", "regression"):
            raise ValueError("unknown kind")
        trials = results[key]
        if not isinstance(trials, list) or len(trials) != k or any(
                t not in ("PASS", "FAIL") for t in trials):
            raise ValueError(f"{key} needs exactly {k} PASS/FAIL results")
        groups.setdefault(kind, []).append([t == "PASS" for t in trials])
    if set(results) != seen:
        raise ValueError("unexpected results")
    report = {}
    for kind, rows in groups.items():
        n = len(rows)
        report[kind] = {"cases": n, "pass@1": sum(row[0] for row in rows) / n,
                        f"pass@{k}": sum(map(any, rows)) / n,
                        f"pass^{k}": sum(map(all, rows)) / n}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--k", type=int, required=True)
    args = parser.parse_args()
    try:
        suite, results = (json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
                          for p in (args.suite, args.results))
        print(json.dumps(score(suite, results, args.k), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))

