"""Example oracle for order-independent ID multiplicity."""
import argparse
import json
from collections import Counter
from pathlib import Path


def counts(path):
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("input exceeds 1 MiB")
    values = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError("expected an array of nonblank strings")
    return Counter(values)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("expected", type=Path)
    p.add_argument("actual", type=Path)
    p.add_argument("--criterion", required=True)
    p.add_argument("--evidence", required=True)
    args = p.parse_args()
    result = {"criterion": args.criterion, "evidence": args.evidence, "version": 1}
    try:
        expected, actual = counts(args.expected), counts(args.actual)
        missing, extra = sum((expected - actual).values()), sum((actual - expected).values())
        result.update(status="FAIL" if missing or extra else "PASS",
                      reason=f"missing={missing}, extra={extra}")
    except (ValueError, OSError, RecursionError):
        result.update(status="UNKNOWN", reason="missing or invalid input")
    print(json.dumps(result, sort_keys=True))
    return {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

