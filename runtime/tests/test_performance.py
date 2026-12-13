import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"
PERF = SKILLS / "kperf"
VERIFY = SKILLS / "kverify"


class Performance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.b = json.loads((PERF / "examples/budget.json").read_text())
        self.d = json.loads((PERF / "examples/measurements.json").read_text())
        self.c = self.d["candidate"]
        self.c["revision"] = "demo-r1"
        self.b["baseline"] = self.d["baseline"]["revision"] = "previous"

    def run_pair(self, expected):
        for name, data in [("budget", self.b), ("data", self.d)]:
            (self.root / name).write_text(json.dumps(data))

        def execute(script, arg1, arg2):
            return subprocess.run(
                [sys.executable, script, arg1, arg2, "demo-r1"],
                capture_output=True,
                text=True,
                cwd=self.root,
                check=False,
            )

        proc = execute(PERF / "scripts/budget.py", "budget", "data")
        result = json.loads(proc.stdout)
        item = result["perf-export"]
        self.assertEqual(item["status"], expected)
        code, action = {
            "PASS": (0, "ACCEPT"),
            "FAIL": (1, "REPAIR"),
            "UNKNOWN": (2, "BLOCKED"),
        }[expected]
        self.assertEqual(proc.returncode, code)
        contract, report = (
            json.loads((VERIFY / "examples" / name).read_text())
            for name in ("contract.json", "report.json")
        )
        contract["checks"].append("perf-export")
        report["check"].update(result)
        for name, data in [("contract", contract), ("report", report)]:
            (self.root / name).write_text(json.dumps(data))
        gate = execute(VERIFY / "scripts/gate.py", "contract", "report")
        self.assertEqual(json.loads(gate.stdout)["action"], action)
        return item

    def test_limit(self):
        self.assertEqual(self.run_pair("PASS")["regression_pct"], 4)
        self.c["samples"] = [110] * 5
        self.run_pair("PASS")
        self.c["samples"] = [111] * 5
        self.assertTrue(self.run_pair("FAIL")["relative_breach"])
        self.b["limit"] = 90
        self.assertTrue(self.run_pair("FAIL")["baseline_breach"])

    def test_higher_better(self):
        self.b.update(direction="higher", limit=85)
        for obj in [self.b, *self.d.values()]:
            obj.update(metric="throughput", unit="ops/s")
        self.c["samples"] = [89] * 5
        self.run_pair("FAIL")
        self.c["samples"] = [130] * 5
        self.run_pair("PASS")

    def test_incomparable(self):
        for key, value in [
            ("revision", "other"),
            ("correct", False),
            ("unit", "s"),
            ("workload", "cold"),
            ("environment", "another"),
            ("samples", [True] * 5),
            ("samples", [100, 100, 100, 100, 450]),
            ("samples", [100] * 4),
            ("samples", [100] * 6),
            ("evidence", ""),
        ]:
            with self.subTest(key=key):
                old = self.c[key]
                self.c[key] = value
                self.assertIsNone(self.run_pair("UNKNOWN")["exit"])
                self.c[key] = old

    def test_zero_base(self):
        self.d["baseline"]["samples"] = [0] * 5
        self.run_pair("UNKNOWN")
        del self.b["max_regression_pct"]
        self.assertIsNone(self.run_pair("PASS")["regression_pct"])
