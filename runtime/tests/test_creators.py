import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"


class CreatorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def cli(self, path, *args, valid=True):
        result = subprocess.run([sys.executable, SKILLS / path, *args],
                                text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0 if valid else 2, result.stderr)
        return result.stdout

    def metrics(self, results, valid=True):
        suite = self.root / "suite.json"
        runs = self.root / "results.json"
        suite.write_text(json.dumps({"evals": [{"id": 1, "kind": "capability"},
                                               {"id": 2, "kind": "regression"}]}))
        runs.write_text(json.dumps(results))
        return self.cli("keval-creator/scripts/metrics.py", suite, runs, "--k", "3", valid=valid)

    def test_metrics(self):
        values = json.loads(self.metrics({1: ["FAIL", "PASS", "PASS"], 2: ["PASS"] * 3}))
        self.assertEqual(values["capability"], {"cases": 1, "pass@1": 0, "pass@3": 1, "pass^3": 0})
        self.assertEqual(values["regression"]["pass^3"], 1)

    def test_incomplete_or_extra(self):
        ok = ["PASS"] * 3
        for runs in ({1: ok}, {1: ok, 2: ok[:2]}, {1: ok, 2: ok, 3: ok},
                     {1: ok, 2: ["PASS", "UNKNOWN", "FAIL"]}):
            self.metrics(runs, valid=False)

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "requires PyYAML")
    def test_blueprint(self):
        example = ROOT / "docs/examples/kverify/blueprint.yaml"
        path = self.root / "draft.yaml"
        cli = "kblueprint-creator/scripts/validate.py"
        self.cli(cli, example, "--root", SKILLS / "kverify")
        for old, new in (("id: gate", "id: review"), ("scripts/gate.py", "../gate.py"),
                         ("max_repairs: 2", "max_repairs: 3"), ("type: tool", "type: unknown"),
                         ("version: 1", "version: 1\nversion: 1"), ("scripts/gate.py", "missing.py")):
            path.write_text(example.read_text().replace(old, new))
            self.cli(cli, path, "--root", SKILLS / "kverify", valid=False)

