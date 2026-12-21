#!/usr/bin/env python3
"""Validate a kno-prose ledger. Stdlib only.

Usage: check_ledger.py LEDGER.json [--root DIR]
Prints {"ok", "errors", "warnings"} as JSON.
Exit 0: consistent. 1: a rule is broken. 2: unreadable or structurally incomplete input.
"""
import json
import os
import sys

CLASSES = {"restates-code", "enforceable", "judgment", "operational", "security"}
DECISIONS = {"keep", "delete", "enforce", "ablate"}
PROTECTED = {"operational", "security"}


def no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def need(obj, key, kind, where):
    if not isinstance(obj, dict) or key not in obj:
        raise ValueError(f"{where}: missing {key!r}")
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, kind):
        raise TypeError(f"{where}.{key}: wrong type")
    return value


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def enforcer_errors(claim, root):
    cid = claim["id"]
    enf = claim.get("enforcer")
    if not isinstance(enf, dict) or not str(enf.get("path", "")).strip() or not str(enf.get("proof", "")).strip():
        return [f"claim {cid}: decision {claim['decision']!r} needs an enforcer with path and proof"]
    if root and not os.path.exists(os.path.join(root, enf["path"])):
        return [f"claim {cid}: enforcer path {enf['path']!r} does not exist under --root"]
    return []


def ablation_errors(cid, ablation):
    scores = {"with": [], "without": []}
    for row in ablation["results"]:
        if row.get("claim") == cid and row.get("condition") in scores:
            vals = row.get("scores")
            if not isinstance(vals, list) or not all(number(v) for v in vals):
                return [f"claim {cid}: ablation scores must be numbers"]
            scores[row["condition"]].extend(vals)
    need_n = max(3, ablation["replicates"])
    for cond, vals in scores.items():
        if len(vals) < need_n:
            return [f"claim {cid}: ablation needs >= {need_n} scores for condition {cond!r}, has {len(vals)}"]
    mean = {c: sum(v) / len(v) for c, v in scores.items()}
    if mean["without"] < mean["with"] - ablation["margin"]:
        return [f"claim {cid}: prune rule fails (without {mean['without']:.3g} < with {mean['with']:.3g} - margin {ablation['margin']})"]
    return []


def check(data, root):
    errors, warnings = [], []
    files = need(data, "files", list, "ledger")
    claims = need(data, "claims", list, "ledger")
    ablation = data.get("ablation")
    for i, f in enumerate(files):
        need(f, "path", str, f"files[{i}]")
        for k in ("bytes_before", "bytes_after"):
            if not number(need(f, k, (int, float), f"files[{i}]")):
                raise ValueError(f"files[{i}].{k}: wrong type")
        if f["bytes_after"] > f["bytes_before"]:
            warnings.append(f"file {f['path']}: grew ({f['bytes_before']} -> {f['bytes_after']})")
    if ablation is not None:
        need(ablation, "prune_rule", str, "ablation")
        need(ablation, "margin", (int, float), "ablation")
        need(ablation, "replicates", int, "ablation")
        need(ablation, "judge", str, "ablation")
        need(ablation, "results", list, "ablation")
    seen = set()
    for i, c in enumerate(claims):
        cid = need(c, "id", str, f"claims[{i}]")
        need(c, "where", str, f"claims[{i}]")
        cls = need(c, "class", str, f"claims[{i}]")
        dec = need(c, "decision", str, f"claims[{i}]")
        if cid in seen:
            errors.append(f"claim {cid}: duplicate id")
        seen.add(cid)
        if cls not in CLASSES:
            errors.append(f"claim {cid}: unknown class {cls!r}")
        if dec not in DECISIONS:
            errors.append(f"claim {cid}: unknown decision {dec!r}")
            continue
        if dec == "enforce" or (dec == "delete" and cls in PROTECTED | {"enforceable"}):
            errors += enforcer_errors(c, root)
        if dec == "delete" and cls == "judgment":
            if ablation is None:
                errors.append(f"claim {cid}: deleting judgment prose needs an ablation")
            else:
                if not ablation["prune_rule"].strip():
                    errors.append("ablation: empty prune_rule")
                if ablation["judge"] != "blinded":
                    errors.append("ablation: judge must be 'blinded'")
                errors += ablation_errors(cid, ablation)
        if dec == "ablate":
            warnings.append(f"claim {cid}: still undecided (ablate)")
    return errors, warnings


def main(argv):
    args = argv[1:]
    root = None
    if "--root" in args:
        i = args.index("--root")
        if i + 1 >= len(args):
            print(json.dumps({"ok": False, "errors": ["--root needs a directory"], "warnings": []}))
            return 2
        root = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print(json.dumps({"ok": False, "errors": ["usage: check_ledger.py LEDGER.json [--root DIR]"], "warnings": []}))
        return 2
    try:
        with open(args[0], encoding="utf-8") as fh:
            data = json.load(fh, object_pairs_hook=no_duplicates)
        errors, warnings = check(data, root)
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": []}))
        return 2
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings}))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
