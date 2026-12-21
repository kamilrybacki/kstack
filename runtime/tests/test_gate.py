import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "skills/kverify"


class Gate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.contract, self.report = (json.loads((ROOT / "examples" / name).read_text())
                                      for name in ("contract.json", "report.json"))

    def run_gate(self, action, revision="demo-r1"):
        paths = [self.root / name for name in ("contract", "report")]
        for path, obj in zip(paths, (self.contract, self.report)):
            path.write_text(json.dumps(obj))
        result = subprocess.run([sys.executable, str(ROOT / "scripts/gate.py"),
                                 *paths, revision], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, ["ACCEPT", "REPAIR", "BLOCKED", "STOP"].index(action),
                         result.stdout + result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["action"], action)
        return out

    def test_covered_example(self):
        self.contract, self.report = (json.loads((ROOT / "examples" / name).read_text())
                                      for name in ("contract-covered.json", "report-covered.json"))
        out = self.run_gate("ACCEPT")
        self.assertEqual((out["missing"], out["warnings"]), ([], []))

    def test_complete_and_stale(self):
        self.run_gate("ACCEPT")
        self.run_gate("BLOCKED", "demo-r2")
        self.report["criterion"]["AC1"]["revision"] = "previous"
        self.run_gate("BLOCKED")

    def test_command_to_gate(self):
        for code, action in [(0, "ACCEPT"), (7, "REPAIR"), (None, "BLOCKED")]:
            command = ([sys.executable, "-c", f"print('diagnostic'); raise SystemExit({code})"]
                       if code is not None else [str(self.root / "no-such-executable")])
            result = subprocess.run([sys.executable, str(ROOT / "scripts/check.py"),
                                     "demo-r1", "export-test", "job-43", "--", *command],
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, ["ACCEPT", "REPAIR", "BLOCKED"].index(action))
            self.report["check"] = json.loads(result.stdout)
            self.assertEqual(self.report["check"]["export-test"]["exit"], code)
            self.run_gate(action)

    def test_high_risk_override(self):
        self.contract.update(policy="off", risk="high")
        self.assertTrue(self.run_gate("ACCEPT")["warnings"])
        review = self.report["reviews"][0]
        for key, value in (("provider", "EXAMPLE-A"), ("model", "model-a"),
                           ("independent", False), ("revision", "previous")):
            old = review[key]
            review[key] = value
            self.run_gate("BLOCKED")
            review[key] = old

    def test_new_risk(self):
        self.report["reviews"] = []
        self.assertTrue(self.run_gate("ACCEPT")["warnings"])
        self.report["risk"] = "high"
        self.run_gate("BLOCKED")

    def test_budget(self):
        self.report["check"]["export-test"]["exit"] = 1
        self.run_gate("REPAIR")
        self.report["repairs"] = 2
        self.run_gate("STOP")
        self.report["repairs"] = 3
        self.run_gate("BLOCKED")

    def test_missing_and_invalid(self):
        self.report["check"]["export-test"]["exit"] = False
        self.run_gate("BLOCKED")
        self.report["check"] = {}
        self.run_gate("BLOCKED")
        self.contract["checks"] = []
        self.run_gate("BLOCKED")

    def test_dimension_and_evidence(self):
        item = self.report["dimension"]["simplicity"]
        item["status"] = "WARN"
        self.assertTrue(self.run_gate("ACCEPT")["warnings"])
        item["status"] = "UNKNOWN"
        self.run_gate("BLOCKED")
        item["status"] = "FAIL"
        self.run_gate("REPAIR")
        item["evidence"] = ""
        self.run_gate("BLOCKED")

    def test_review_fails(self):
        self.contract["risk"] = "high"
        self.report["reviews"][0]["status"] = "FAIL"
        self.report["reviews"][0]["reproducer"] = "pytest -k pagination reproduces the gap"
        self.run_gate("REPAIR")

    def test_unreproduced_finding_is_advisory(self):
        # A reviewer FAIL without a reproducer is a claim, not a failure:
        # it neither consumes a repair nor earns cross-provider credit.
        review = self.report["reviews"][0]
        review["status"] = "FAIL"
        out = self.run_gate("ACCEPT")
        self.assertEqual(out["failed"], [])
        self.assertIn("review/0 unreproduced", out["warnings"])
        self.assertFalse(out["cross_provider_pass"])
        review["reproducer"] = "   "
        self.assertEqual(self.run_gate("ACCEPT")["failed"], [])
        self.contract["policy"] = "required"
        self.assertIn("cross-provider review", self.run_gate("BLOCKED")["missing"])
        review["reproducer"] = "pytest -k pagination reproduces the gap"
        self.assertEqual(self.run_gate("REPAIR")["failed"], ["review/0"])
        self.report["repairs"] = 2
        self.run_gate("STOP")

    def covered(self, discriminates=True):
        self.contract["coverage"] = {"AC1": ["export-test"]}
        self.report["criterion"] = {}
        self.report["reviews"] = []
        if discriminates:
            self.report["check"]["export-test"]["discriminates"] = {
                "mutant_exit": 1, "evidence": "run-42/mutant-drop-page-2 fails"}

    def test_covered_criterion_needs_no_model_review(self):
        self.covered()
        self.contract["policy"] = "required"
        out = self.run_gate("ACCEPT")
        self.assertEqual((out["missing"], out["failed"], out["warnings"]), ([], [], []))
        self.report["check"]["export-test"]["exit"] = 1
        self.assertEqual(self.run_gate("REPAIR")["failed"], ["check/export-test"])

    def test_covered_does_not_lower_high_risk(self):
        self.covered()
        self.contract["risk"] = "high"
        self.run_gate("BLOCKED")

    def test_nondiscriminating_check_falls_back_to_review(self):
        self.covered(discriminates=False)
        out = self.run_gate("BLOCKED")
        self.assertIn("criterion/AC1", out["missing"])
        self.assertIn("check/export-test not shown to discriminate", out["warnings"])
        for bad in ({"mutant_exit": 0, "evidence": "x"}, {"mutant_exit": True, "evidence": "x"},
                    {"mutant_exit": 1, "evidence": " "}, {"mutant_exit": 1}):
            self.report["check"]["export-test"]["discriminates"] = bad
            self.run_gate("BLOCKED")

    def test_partial_coverage_still_requires_review_for_the_rest(self):
        self.covered()
        self.contract["criteria"] = ["AC1", "AC2"]
        self.contract["policy"] = "required"
        self.assertEqual(self.run_gate("BLOCKED")["missing"],
                         ["criterion/AC2", "cross-provider review"])

    def test_invalid_coverage(self):
        for bad in ({"AC9": ["export-test"]}, {"AC1": ["nope"]}, {"AC1": []}, ["AC1"],
                    {"AC1": "export-test"}):
            self.covered()
            self.contract["coverage"] = bad
            self.run_gate("BLOCKED")

