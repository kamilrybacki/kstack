import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"


class QA(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def cli(self, name, *args, code=0):
        proc = subprocess.run([sys.executable, SKILLS / name, *args], cwd=self.root,
                              text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, code, proc.stderr)
        return proc.stdout.strip()

    def test_benchmark(self):
        script = "kbenchmark/scripts/compare.py"
        suite = self.write("suite", {"evals": [{"id": n, "kind": "regression"} for n in "ABC"]})
        ok, unstable, fail = ["PASS"] * 3, ["FAIL", "PASS", "PASS"], ["FAIL"] * 3
        base = self.write("base", {"A": ok, "B": fail, "C": fail})
        cand = self.write("cand", {"A": unstable, "B": ok, "C": fail})
        report = json.loads(self.cli(script, suite, base, cand, "--k", "3"))["regression"]
        self.assertEqual(report["pass^3"]["lost"], ["A"])
        self.assertEqual(report["pass^3"]["gained"], ["B"])
        self.assertEqual(report["pass@3"]["failed_both"], ["C"])
        self.assertEqual(report["pass@3"]["lost"], [])
        self.write("cand", {"A": ok})
        self.cli(script, suite, base, cand, "--k", "3", code=2)

    def test_replay(self):
        script = "kreplay/scripts/capsule.py"
        req = {"tool": "test.write", "args": {"value": True}}
        doc = {
            "version": 1,
            "run": "trial",
            "revision": "r1",
            "environment": "demo",
            "versions": {"model": "fixture"},
            "contract": {"AC1": "write"},
            "outcome": {"AC1": "PASS"},
            "calls": [{"request": req, "response": "recorded"}],
        }
        path = self.write("capsule", doc)
        digest = self.cli(script, "seal", path)
        requests = self.write("requests", [req])
        replay = (script, "replay", path, digest, requests)
        self.assertEqual(json.loads(self.cli(*replay))["responses"], ["recorded"])
        for calls in ([], [req, req], [{"tool": "test.write", "args": {"value": 1}}]):
            self.write("requests", calls)
            self.assertEqual(self.cli(*replay, code=2), "")
        self.write("requests", [req])
        doc["calls"][0]["response"] = "modified"
        self.write("capsule", doc)
        self.assertEqual(self.cli(*replay, code=2), "")
        del doc["calls"][0]["response"]
        self.cli(script, "seal", self.write("capsule", doc), code=2)

    def test_grader(self):
        for expected, actual, status, code in [
            ([], [], "PASS", 0), (["a","b"], ["b","a"], "PASS", 0),
            (["a","a","b"], ["a","b","b"], "FAIL", 1), ([], {}, "UNKNOWN", 2)]:
            args = ("kgrader-creator/scripts/grade_ids.py", self.write("expected", expected),
                    self.write("actual", actual), "--criterion", "AC1", "--evidence", "run1")
            out = self.cli(*args, code=code)
            self.assertEqual(json.loads(out)["status"], status)
            self.assertEqual(out, self.cli(*args, code=code))

    def test_prose_ledger(self):
        script = "kno-prose/scripts/check_ledger.py"
        ledger = {
            "files": [{"path": "AGENTS.md", "bytes_before": 900, "bytes_after": 500}],
            "claims": [
                {"id": "c1", "where": "AGENTS.md:3", "class": "enforceable", "decision": "enforce",
                 "enforcer": {"path": "lint.py", "proof": "fails on commit abc"}},
                {"id": "c2", "where": "AGENTS.md:9", "class": "judgment", "decision": "delete"},
                {"id": "c3", "where": "AGENTS.md:12", "class": "security", "decision": "keep"},
            ],
            "ablation": {"prune_rule": "prune if without >= with - margin", "margin": 0.5,
                         "replicates": 3, "judge": "blinded", "results": [
                             {"claim": "c2", "condition": "with", "scores": [7, 8, 7]},
                             {"claim": "c2", "condition": "without", "scores": [7, 7, 8]}]},
        }
        self.assertTrue(json.loads(self.cli(script, self.write("ledger", ledger)))["ok"])
        mutations = [
            lambda r: r["claims"][2].update(decision="delete"),
            lambda r: r["claims"][2].update(decision="delete", enforcer={"path": "x", "proof": " "}),
            lambda r: r["claims"][0].pop("enforcer"),
            lambda r: r["claims"][0].pop("enforcer") or r["claims"][0].update(decision="delete"),
            lambda r: r["claims"].append(dict(r["claims"][2])),
            lambda r: r["claims"][1].update(**{"class": "mystery"}),
            lambda r: r["claims"][1].update(decision="maybe"),
            lambda r: r["ablation"].update(judge="self"),
            lambda r: r["ablation"].update(prune_rule=" "),
            lambda r: r["ablation"]["results"][1].update(scores=[1, 1, 1]),
            lambda r: r["ablation"]["results"][1].update(scores=[7, 7]),
            lambda r: r["ablation"]["results"].pop(),
            lambda r: r["ablation"]["results"][0].update(scores=["a", 1, 2]),
            lambda r: r.pop("ablation"),
        ]
        for mutate in mutations:
            fresh = json.loads(json.dumps(ledger))
            mutate(fresh)
            out = json.loads(self.cli(script, self.write("ledger", fresh), code=1))
            self.assertFalse(out["ok"])
            self.assertTrue(out["errors"])
        root = self.root / "repo"
        root.mkdir()
        self.cli(script, self.write("ledger", ledger), "--root", str(root), code=1)
        (root / "lint.py").write_text("", encoding="utf-8")
        self.cli(script, self.write("ledger", ledger), "--root", str(root))
        grew = json.loads(json.dumps(ledger))
        grew["files"][0]["bytes_after"] = 901
        grew["claims"][1]["decision"] = "ablate"
        out = json.loads(self.cli(script, self.write("ledger", grew)))
        self.assertTrue(out["ok"] and len(out["warnings"]) == 2)
        self.cli(script, self.write("ledger", []), code=2)
        self.cli(script, self.write("ledger", {"files": []}), code=2)
        broken = json.loads(json.dumps(ledger))
        broken["claims"][0]["id"] = 5
        self.cli(script, self.write("ledger", broken), code=2)
        (self.root / "dup.json").write_text('{"files": [], "files": []}', encoding="utf-8")
        self.cli(script, self.root / "dup.json", code=2)
        self.cli(script, self.root / "missing.json", code=2)

    def test_scout_report(self):
        script = "kscout/scripts/check_report.py"
        text = "Licensed under the MIT License.\nSelf-hosting\n  is   supported."
        report = {
            "criteria": [{"id": "lic", "required": True}, {"id": "host", "required": True}],
            "sources": [{"id": "s1", "repo": "https://example.invalid/a", "text": text}],
            "projects": [{"repo": "https://example.invalid/a", "assessments": [
                {"criterion": "lic", "verdict": "Matches", "basis": "documented",
                 "citations": [{"source": "s1", "excerpt": "MIT License"}]},
                {"criterion": "host", "verdict": "Matches", "basis": "documented",
                 "citations": [{"source": "s1", "excerpt": "Self-hosting is supported"}]}]}],
            "shortlist": [{"repo": "https://example.invalid/a", "tradeoffs": "none known"}],
        }
        path = self.write("report", report)
        self.assertTrue(json.loads(self.cli(script, path))["ok"])
        assess = report["projects"][0]["assessments"]
        mutations = [
            lambda: assess[0]["citations"][0].update(excerpt="Apache License"),
            lambda: assess[0].update(citations=[]),
            lambda: assess[0].update(verdict="Matches", basis="unknown"),
            lambda: assess[1].update(verdict="Maybe"),
            lambda: assess[0].update(verdict="Does not match"),
            lambda: assess.pop(),
            lambda: assess[0]["citations"][0].update(excerpt="mit license"),
            lambda: assess[0].update(citations=[assess[0]["citations"][0]] * 4),
            lambda: assess[0].update(verdict="Needs review", citations=[]),
            lambda: fresh["sources"].append({"id": "s2", "repo": "https://example.invalid/b", "text": "MIT License"})
            or assess[0]["citations"][0].update(source="s2"),
            lambda: fresh["sources"].append({"id": "s1", "repo": "https://example.invalid/a", "text": "x"}),
            lambda: fresh["criteria"].append({"id": "lic", "required": False}),
            lambda: fresh["projects"].append(json.loads(json.dumps(fresh["projects"][0]))),
            lambda: fresh["shortlist"].append(fresh["shortlist"][0]),
            lambda: fresh["projects"].append({**fresh["projects"][0], "repo": "HTTPS://EXAMPLE.INVALID/A"}),
            lambda: fresh["shortlist"][0].update(tradeoffs="  "),
            lambda: fresh["shortlist"][0].update(tradeoffs=True),
        ]
        for mutate in mutations:
            fresh = json.loads(json.dumps(report))
            assess = fresh["projects"][0]["assessments"]
            mutate()
            out = json.loads(self.cli(script, self.write("report", fresh), code=1))
            self.assertFalse(out["ok"])
            self.assertTrue(out["errors"])
        unknown = json.loads(json.dumps(report))
        unknown["projects"][0]["assessments"][1] = {
            "criterion": "host", "verdict": "Needs review", "basis": "unknown", "citations": []}
        out = json.loads(self.cli(script, self.write("report", unknown)))
        self.assertTrue(out["ok"] and out["warnings"])
        self.cli(script, self.write("report", []), code=2)
        self.cli(script, self.write("report", {"criteria": [{"id": "c"}]}), code=2)
        incomplete = json.loads(json.dumps(report))
        del incomplete["shortlist"]
        self.cli(script, self.write("report", incomplete), code=2)
        stringy = json.loads(json.dumps(report))
        stringy["criteria"][0]["required"] = "false"
        self.cli(script, self.write("report", stringy), code=2)
        for mutate in (
            lambda r: r["projects"][0]["assessments"][0].update(verdict=[]),
            lambda r: r["projects"][0]["assessments"][0].update(criterion={}),
            lambda r: r["sources"][0].update(text=5),
            lambda r: r["shortlist"][0].update(repo=[]),
            lambda r: r["projects"][0]["assessments"][0]["citations"][0].update(source=[]),
        ):
            weird = json.loads(json.dumps(report))
            mutate(weird)
            self.cli(script, self.write("report", weird), code=2)
        (self.root / "dup.json").write_text('{"criteria": [], "criteria": []}')
        self.cli(script, self.root / "dup.json", code=2)
        blank = json.loads(json.dumps(report))
        blank["criteria"][0]["id"] = " "
        self.cli(script, self.write("report", blank), code=2)
        deep = self.root / "deep.json"
        deep.write_text("[" * 20000 + "]" * 20000)
        self.cli(script, deep, code=2)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "requires PyYAML")
    def test_inventory(self):
        script = "kskill-audit/scripts/inventory.py"
        for name in ("alpha", "beta"):
            folder = self.root / name
            folder.mkdir()
            (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: same\n---\n[doc](lost.md)")
        report = json.loads(self.cli(script, self.root, code=1))
        self.assertEqual(len(report["findings"]), 3)
        self.assertFalse(json.loads(self.cli(script, SKILLS))["findings"])

