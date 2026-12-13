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

