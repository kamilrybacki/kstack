"""Compare matched, fixed-size keval-creator batches with no external calls."""
import argparse
import json
from pathlib import Path


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def compare(suite, base, candidate, k):
    cases = suite["evals"]
    if not isinstance(cases, list) or not cases or k < 1:
        raise ValueError("nonempty suite and positive k required")
    groups, seen = {}, set()
    for case in cases:
        key, kind = case["id"], case["kind"]
        if type(key) not in (int, str) or not str(key).strip() or str(key) in seen:
            raise ValueError("invalid or duplicate case ID")
        key = str(key)
        seen.add(key)
        if kind not in ("capability", "regression"):
            raise ValueError("invalid kind")
        for batch in (base, candidate):
            row = batch[key]
            if not isinstance(row, list) or len(row) != k or any(t not in ("PASS", "FAIL") for t in row):
                raise ValueError("invalid trials for " + key)
        groups.setdefault(kind, []).append(key)
    if set(base) != seen or set(candidate) != seen:
        raise ValueError("unmatched trials")

    output = {}
    for kind, keys in groups.items():
        metrics = {}
        for label, meets in (("pass@1", lambda t: t[0] == "PASS"),
                             (f"pass@{k}", lambda t: "PASS" in t),
                             (f"pass^{k}", lambda t: "FAIL" not in t)):
            before = {key for key in keys if meets(base[key])}
            after = {key for key in keys if meets(candidate[key])}
            metrics[label] = {
                "cases": len(keys),
                "baseline": len(before),
                "candidate": len(after),
                "lost": sorted(before - after),
                "gained": sorted(after - before),
                "failed_both": sorted(set(keys) - (before | after)),
            }
        output[kind] = metrics
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("suite", "baseline", "candidate"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--k", type=int, required=True)
    args = parser.parse_args()
    try:
        inputs = [json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
                  for p in (args.suite, args.baseline, args.candidate)]
        print(json.dumps(compare(*inputs, args.k), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.error(str(error))

