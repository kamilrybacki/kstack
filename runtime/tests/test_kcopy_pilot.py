import json

import pytest

from tools import kcopy_pilot as pilot


@pytest.mark.parametrize(
    ("reproduces", "expected"),
    [(True, "REVIEW"), (False, "INCIDENT_NOT_REPRODUCED")],
)
def test_pilot_decision_preserves_preexisting_failures(tmp_path, monkeypatch, reproduces, expected):
    fixes, regresses = pilot.VARIANTS
    failing = {(name, "1") for name in ("baseline", fixes, regresses)}
    failing.add((regresses, "2"))
    if reproduces:
        failing.add(("baseline", pilot.INCIDENT))

    def grade(rows, cases):
        return {
            row["id"]: {"verdict": "FAIL" if (row["variant"], row["case"]) in failing else "PASS"}
            for row in rows
        }

    monkeypatch.setattr(pilot, "codex", lambda *args: "Copy")
    monkeypatch.setattr(pilot, "grade", grade)
    output = tmp_path / "pilot"
    pilot.run(output, 2)

    report = json.loads((output / "report.json").read_text())
    assert report["decision"] == expected
    assert report["candidates_for_review"] == ([fixes] if reproduces else [])


def test_grader_sees_only_one_answer_and_no_variant(monkeypatch):
    def codex(model, prompt, schema):
        assert model == pilot.GRADER
        sample = json.loads(prompt.split("\n", 1)[1])
        assert set(sample) == {"prompt", "criterion", "answer"}
        assert sample["answer"] in {"answer A", "answer B"}
        return json.dumps({"verdict": "PASS", "reason": sample["answer"]})

    monkeypatch.setattr(pilot, "codex", codex)
    rows = [
        {"id": "T01", "case": "1", "variant": "base", "answer": "answer A"},
        {"id": "T02", "case": "1", "variant": "candidate", "answer": "answer B"},
    ]
    cases = {"1": {"prompt": "Brief", "expected_output": "Rubric"}}

    assert pilot.grade(rows, cases) == {
        "T01": {"verdict": "PASS", "reason": "answer A"},
        "T02": {"verdict": "PASS", "reason": "answer B"},
    }
