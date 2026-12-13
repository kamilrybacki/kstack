"""Check a local human review export against a separately selected contract."""

import argparse
import json
from pathlib import Path


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate(contract, data):
    require(
        type(contract["version"]) is int and contract["version"] == 1,
        "unsupported contract",
    )
    require(type(data["version"]) is int and data["version"] == 1, "unsupported export")
    for field in ("artifact", "revision", "decision"):
        require(
            isinstance(data[field], str)
            and data[field].strip()
            and data[field] == contract[field],
            "mismatch: " + field,
        )
    stage = contract.get("stage", "prototype")
    require(
        stage in ("prototype", "implementation")
        and data.get("stage", "prototype") == stage,
        "wrong review stage",
    )
    if stage == "implementation":
        baseline = contract["baseline"]
        require(
            isinstance(baseline, dict)
            and baseline == data["baseline"]
            and all(
                isinstance(baseline.get(k), str) and baseline[k].strip()
                for k in ("revision", "variant")
            ),
            "wrong baseline",
        )
    choices = contract["choices"]
    require(
        isinstance(choices, list)
        and choices
        and all(isinstance(c, str) and c.strip() for c in choices)
        and len(choices) == len(set(choices)),
        "invalid choices",
    )
    require(isinstance(contract["scenarios"], dict), "invalid scenarios")
    verdict, choice = data["verdict"], data["choice"]
    allowed = (
        ("accept", "revise", "unsure")
        if stage == "implementation"
        else ("choose", "revise", "unsure", "tie", "neither")
    )
    require(verdict in allowed, "invalid verdict")
    require(
        choice in choices if verdict == "choose" else choice is None, "invalid choice"
    )
    notes = data["notes"]
    require(isinstance(notes, list) and len(notes) <= 100, "invalid notes")
    for note in notes:
        limit = contract["scenarios"][note["scenario"]]
        require(
            note["variant"] in choices
            and type(note["step"]) is int
            and note["step"] >= 0
            and (limit is None or type(limit) is int and note["step"] <= limit),
            "invalid anchor",
        )
        if "events" in contract:
            trace = note["trace"]
            require(
                isinstance(trace, list)
                and len(trace) == note["step"]
                and all(event in contract["events"] for event in trace),
                "invalid trace",
            )
            if limit is not None:
                require(
                    trace == contract["traces"][note["scenario"]][: note["step"]],
                    "wrong sequence",
                )
        require(
            isinstance(note["text"], str) and 0 < len(note["text"].strip()) <= 2000,
            "invalid note",
        )
    require(verdict != "revise" or notes, "revision needs a note")
    return {
        "stage": stage,
        "artifact": data["artifact"],
        "revision": data["revision"],
        "decision": data["decision"],
        "verdict": verdict,
        "choice": choice,
        "notes": len(notes),
        "status": "STRUCTURE_VALID",
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("contract", type=Path)
    p.add_argument("feedback", type=Path)
    args = p.parse_args()
    try:
        docs = [
            json.loads(f.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
            for f in (args.contract, args.feedback)
        ]
        print(json.dumps(validate(*docs), sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        p.error(str(exc))
