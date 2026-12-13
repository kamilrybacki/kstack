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
        self.run_gate("REPAIR")

