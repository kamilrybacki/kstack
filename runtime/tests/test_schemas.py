import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"
FIXTURES = SCHEMAS / "fixtures"
EXAMPLES = SCHEMAS / "examples" / "kverify"

KINDS = (
    "skill-manifest",
    "blueprint",
    "kstack-lock",
    "evaluation",
    "verification-report",
    "capsule",
)
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class MigrationEvidence(unittest.TestCase):
    def test_incomplete_cannot_pass(self):
        from schemas.migrate_legacy import migrate_report
        folder = ROOT / "skills/kverify/examples"
        contract = load(folder / "contract.json")
        for change in (
            lambda r: r["criterion"]["AC1"].update(status="UNKNOWN"),
            lambda r: r["criterion"].clear(),
            lambda r: r["dimension"]["scope"].pop("evidence"),
            lambda r: r["check"]["export-test"].update(exit=None),
            lambda r: r["check"]["export-test"].update(revision="old"),
            lambda r: r.update(risk="high", reviews=[]),
        ):
            report = load(folder / "report.json")
            self.assertEqual(migrate_report(contract, report)["verdict"], "PASS")
            change(report)
            self.assertEqual(migrate_report(contract, report)["verdict"], "INCOMPLETE")


def clone(value):
    return json.loads(json.dumps(value))


def schema(kind):
    return load(SCHEMAS / f"{kind}.v1.schema.json")


def errors(kind, instance):
    return list(jsonschema.Draft202012Validator(schema(kind)).iter_errors(instance))


class SchemaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def migrate(self, *args):
        return subprocess.run(
            [sys.executable, "schemas/migrate_legacy.py", *args],
            cwd=ROOT, text=True, capture_output=True,
            check=False,
        )

    def validate_cli(self, *args):
        return subprocess.run(
            [sys.executable, "schemas/validate.py", *args],
            cwd=ROOT, text=True, capture_output=True,
            check=False,
        )

    def test_all_schemas_meta_valid(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                path = SCHEMAS / f"{kind}.v1.schema.json"
                self.assertTrue(path.is_file(), path)
                document = load(path)
                self.assertEqual(document["$schema"], DRAFT_2020_12)
                jsonschema.Draft202012Validator.check_schema(document)
                self.assertEqual(document["properties"]["kind"]["const"], kind)
                self.assertEqual(document["properties"]["schema_version"]["const"], 1)

    def test_fixtures(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                valid = load(FIXTURES / f"{kind}.valid.json")
                self.assertEqual(errors(kind, valid), [])
                invalid = load(FIXTURES / f"{kind}.invalid.json")
                self.assertGreater(len(errors(kind, invalid)), 0)

    def test_wrong_schema_version_all_kinds(self):
        for kind in KINDS:
            valid = load(FIXTURES / f"{kind}.valid.json")
            for version in (2, "1"):
                with self.subTest(kind=kind, schema_version=version):
                    instance = clone(valid)
                    instance["schema_version"] = version
                    self.assertGreater(len(errors(kind, instance)), 0)

    def test_unknown_step_kind(self):
        instance = load(FIXTURES / "blueprint.valid.json")
        instance["steps"][0]["type"] = "quantum"
        self.assertGreater(len(errors("blueprint", instance)), 0)

    def test_limits_exceeded(self):
        blueprint = load(FIXTURES / "blueprint.valid.json")

        over_repairs = clone(blueprint)
        over_repairs["limits"]["max_repairs"] = 3
        self.assertGreater(len(errors("blueprint", over_repairs)), 0)

        too_many_steps = clone(blueprint)
        too_many_steps["steps"] = [
            {"id": f"step-{index}", "type": "human"} for index in range(101)
        ]
        self.assertGreater(len(errors("blueprint", too_many_steps)), 0)

        report = load(FIXTURES / "verification-report.valid.json")
        over_budget = clone(report)
        over_budget["run"]["repairs"] = 3
        self.assertGreater(len(errors("verification-report", over_budget)), 0)

    def test_examples_coherent(self):
        instances = {}
        for path in sorted(EXAMPLES.glob("*.v1.json")):
            with self.subTest(path=path.name):
                instance = load(path)
                self.assertEqual(errors(instance["kind"], instance), [])
                instances[instance["kind"]] = instance
        self.assertEqual(set(instances), set(KINDS))

        manifest = instances["skill-manifest"]
        for entry in manifest["files"]:
            data = (EXAMPLES / entry["path"]).read_bytes()
            with self.subTest(file=entry["path"]):
                self.assertEqual(len(data), entry["size"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])

        lock = instances["kstack-lock"]
        capsule = instances["capsule"]
        self.assertEqual(lock["package"]["name"], capsule["contract"]["name"])
        self.assertEqual(lock["package"]["version"], capsule["contract"]["version"])
        self.assertEqual(lock["package"]["digest"], capsule["contract"]["digest"])

        report = instances["verification-report"]
        self.assertEqual(report["run"]["run_id"], capsule["run_id"])
        self.assertEqual(report["revision"], capsule["revision"])

        step_ids = {step["id"] for step in instances["blueprint"]["steps"]}
        for call in capsule["calls"]:
            self.assertIn(call["step_id"], step_ids)
        self.assertFalse(capsule["replay"]["execute_tools"])

    def test_migration(self):
        blueprint_out = self.root / "blueprint.v1.json"
        result = self.migrate(
            "blueprint", "docs/examples/kverify/blueprint.yaml",
            "--out", str(blueprint_out),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(errors("blueprint", load(blueprint_out)), [])

        report_out = self.root / "verification-report.v1.json"
        result = self.migrate(
            "verification-report",
            "skills/kverify/examples/contract.json",
            "skills/kverify/examples/report.json",
            "--out", str(report_out),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(errors("verification-report", load(report_out)), [])

    def test_migration_refusals(self):
        bad_json = self.root / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        empty_json = self.root / "empty.json"
        empty_json.write_text("{}", encoding="utf-8")
        pre_versioned = self.root / "blueprint.v2.yaml"
        pre_versioned.write_text(
            "schema_version: 2\nversion: 1\nname: kverify\n", encoding="utf-8"
        )

        cases = {
            "kperf": ("kperf",),
            "missing-file": ("blueprint", str(self.root / "missing.yaml")),
            "invalid-json": (
                "verification-report", str(bad_json), str(empty_json),
            ),
            "unknown-kind": ("bogus",),
            "pre-versioned": ("blueprint", str(pre_versioned)),
        }
        for label, args in cases.items():
            with self.subTest(case=label):
                result = self.migrate(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_validate_cli(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                valid = self.validate_cli(
                    kind, str(FIXTURES / f"{kind}.valid.json")
                )
                self.assertEqual(valid.returncode, 0, valid.stderr)
                invalid = self.validate_cli(
                    kind, str(FIXTURES / f"{kind}.invalid.json")
                )
                self.assertEqual(invalid.returncode, 2, invalid.stderr)

        unknown = self.validate_cli(
            "bogus", str(FIXTURES / "blueprint.valid.json")
        )
        self.assertEqual(unknown.returncode, 2)


if __name__ == "__main__":
    unittest.main()
