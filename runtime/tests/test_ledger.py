import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills/kplan/scripts/ledger.py"


class Ledger(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name

    def cli(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.root,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode == 0, ok, r.stderr)
        return r.stdout

    def test_graph(self):
        self.cli("add", "B", "second", "A", ok=False)
        self.cli("add", "A", "first")
        self.cli("add", "B", "second", "A")
        self.cli("claim", "B", ok=False)
        self.cli("claim", "A")
        self.cli("claim", "A", ok=False)
        self.cli("finish", "A", "verified")
        self.cli("claim", "B")
        self.assertIn("B | active", self.cli("list"))

    def test_history(self):
        self.cli("add", "A", "task")
        self.cli("add", "A", "duplicate", ok=False)
        self.cli("finish", "A", "premature", ok=False)
        self.cli("claim", "A")
        self.cli("finish", "A", " ", ok=False)
        self.cli("note", "A", "needs review")
        self.cli("release", "A", "offline")
        report = self.cli("list")
        self.assertIn("needs review", report)
        self.assertIn("A | open", report)
        self.assertNotIn("duplicate", report)

