import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"
NAMES = ["kvoice-creator", "kvoice", "kwrite", "kedit", "kcopy", "ksocial", "kdeck"]


class EditorialTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.skill = self.root / "kvoice-creator"
        shutil.copytree(SKILLS / self.skill.name, self.skill)
        example = (self.skill / "references/format.md").read_text(encoding="utf-8")
        self.guide, metadata = re.findall(r"^\x60{3}(?:markdown|json)\n(.*?)^\x60{3}", example, re.MULTILINE | re.DOTALL)
        self.meta = json.loads(metadata)

    def build(self, staging="out", ok=True, raw=None):
        (self.root / "profile.json").write_text(
            raw if raw is not None else json.dumps(self.meta), encoding="utf-8")
        (self.root / "voice.md").write_text(self.guide, encoding="utf-8")
        run = subprocess.run([sys.executable, "scripts/build.py", self.root, self.root / staging],
                             cwd=self.skill, capture_output=True, text=True, check=False)
        if ok:
            self.assertEqual(run.returncode, 0, run.stderr)
            return json.loads(run.stdout)
        self.assertEqual(run.returncode, 2, run.stderr)

    def test_build_private_reproducible_candidate(self):
        result = self.build()
        self.assertEqual(result, self.build("again"))
        self.assertEqual(result["candidate"], "voice-sklep-pl-r1")
        folder = self.root / "out" / result["candidate"]
        bundle = [p for p in folder.rglob("*") if p.is_file()]
        self.assertEqual(len(bundle), 3)
        for file in bundle:
            self.assertNotIn("s3", file.read_text(encoding="utf-8"))
        self.guide += "Dodatkowa reguła. [s1]\n"
        self.assertNotEqual(result["sha256"], self.build("changed")["sha256"])
        self.build(ok=False)
        self.assertNotEqual((folder / "references/voice.md").read_text(encoding="utf-8"), self.guide)

    def test_invalid_profiles_no_output(self):
        original = self.meta.copy()
        for field, value in [("training", ["s3"]), ("training", ["s1", "s1"]),
                             ("training", ["s1"]), ("holdout", []), ("version", 2),
                             ("revision", True), ("revision", 2), ("id", "../unsafe"),
                             ("channel", "pl\nname: bad"), ("measurements", {"words": -1}),
                             ("samples", ["private"])]:
            with self.subTest(field=field, value=value):
                self.meta = {**original, field: value}
                self.build(ok=False)
        self.build(ok=False, raw='{"id":"x","id":"y"}')
        self.assertFalse((self.root / "out").exists())

    def test_guide_rejects_bad_evidence(self):
        original = self.guide
        for marker in ["[s3]", "[missing]", "", "[s1", "[s1][s3]"]:
            with self.subTest(marker=marker):
                self.guide = original.replace("[s1]", marker)
                self.build(ok=False)

    def test_suites(self):
        for name in NAMES:
            for file in ("evals", "selection"):
                data = json.loads((SKILLS / name / f"evals/{file}.json").read_text(encoding="utf-8"))
                self.assertEqual(data["skill_name"], name)
                cases = data["evals"]
                self.assertEqual(len({case["id"] for case in cases}), len(cases))
                for case in cases:
                    self.assertTrue(case["prompt"] and case["expected_output"])
                    self.assertIn(case["kind"], {"capability", "regression"})
                    self.assertIn(case["grader"], {"code", "human", "model"})
