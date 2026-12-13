import copy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kstack_core.package import encode, read, sha
from kstack_core.store import Store

from kstack import engine
from kstack.adapter import response, spec
from kstack.cli import summary
from kstack.evidence import export, replay
from schemas.validate import validate

ROOT = Path(__file__).resolve().parents[1]


class Runtime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.candidate = self.root / "candidate"
        self.candidate.mkdir()
        self.code = self.candidate / "feature.py"
        self.code.write_text("answer=42")
        self.db = Store(self.root / "runs.sqlite3")
        self.pkg = engine.package(ROOT)
        self.spec = spec()

    def start(self):
        return engine.start(self.db, "test", self.pkg, self.candidate, self.spec)

    def send(self, s, case="pass"):
        return engine.resume(
            Store(self.db.path), "test", self.pkg, response(s["request"], case)
        )

    def finish(self, s, case="pass"):
        for _ in range(3):
            if s["status"] != "WAITING":
                break
            s = self.send(s, case)
        return s

    def test_plan_and_modified_dependency(self):
        package = self.root / "checkout"
        for name in ("kverify", "kperf"):
            shutil.copytree(ROOT / "skills" / name, package / "skills" / name)
        shutil.copyfile(ROOT / "kstack.lock", package / "kstack.lock")
        pkg = engine.package(package)
        self.assertEqual(list(pkg.dependencies), ["kverify", "kperf"])
        self.assertFalse((package / ".kstack").exists())
        budget = package / "skills/kperf/scripts/budget.py"
        original = budget.read_bytes()
        budget.write_bytes(original + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            engine.package(package)
        budget.write_bytes(original)
        pin = package / "kstack.lock"
        original = pin.read_bytes()
        pin.write_bytes(encode({**read(pin), "pinned": False}))
        with self.assertRaises(ValueError):
            engine.package(package)
        pin.write_bytes(original)
        manifest = package / "skills/kperf/skill-manifest.v1.json"
        doc = read(manifest)
        for bad in ["../secret", "C:/bad", "/tmp/file", "a\\..\\b"]:
            doc["files"][0]["path"] = bad
            manifest.write_bytes(encode(doc))
            with self.assertRaisesRegex(ValueError, "path|invalid skill-manifest"):
                engine.package(package)

    def test_wrong_digest_and_duplicate_start(self):
        s = self.start()
        with self.assertRaises(sqlite3.IntegrityError):
            self.start()
        pkg = copy.copy(self.pkg)
        pkg.digest = "wrong"
        with self.assertRaises(ValueError):
            engine.resume(self.db, "test", pkg, response(s["request"]))
        self.code.write_text("answer=44")
        with self.assertRaises(ValueError):
            self.send(s)
        self.assertEqual(s, self.db.get("test"))

    def test_atomic_two_process_resume(self):
        s = self.start()
        reply = self.root / "reply.json"
        reply.write_bytes(encode(response(s["request"])))
        args = [
            sys.executable,
            "-c",
            "from kstack.cli import main; raise SystemExit(main())",
            "--root",
            str(ROOT),
            "--db",
            str(self.db.path),
            "resume",
            "test",
            str(reply),
        ]
        workers = [
            subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for _ in range(2)
        ]
        results = [w.communicate(timeout=50) for w in workers]
        self.assertEqual(sorted(w.returncode for w in workers), [0, 2], results)
        after = self.db.get("test")
        self.assertEqual(
            [e["request"]["step"] for e in after["events"]],
            ["syntax", "collect", "performance"],
        )
        self.assertEqual(after["request"]["step"], "review")

    def test_interruption_after_claim(self):
        with (
            patch("kstack.scripts.execute", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.start()
        with patch("kstack.scripts.execute") as run:
            s = engine.advance(self.db, "test", self.pkg)
            self.assertEqual(summary(s)["status"], "BLOCKED")
            run.assert_not_called()

    def test_harness_binding(self):
        s = self.send(self.send(self.start()))
        self.assertEqual(s["request"]["kind"], "human")
        for field in (
            "run",
            "step",
            "stage",
            "revision",
            "version",
            "digest",
            "token",
            "kind",
            "attempt",
        ):
            msg = response(s["request"])
            msg["request"] = dict(s["request"], **{field: "prototype"})
            with self.assertRaises(ValueError):
                engine.resume(self.db, "test", self.pkg, msg)
        self.assertEqual(self.db.get("test"), s)
        self.assertEqual(self.send(s)["status"], "ACCEPT")
        with self.assertRaises(ValueError):
            self.send(s)

    def test_denial(self):
        self.assertEqual(self.send(self.start(), "denied")["status"], "BLOCKED")

    def test_high_risk(self):
        self.spec["contract"].update(policy="off", risk="high")
        s = self.finish(self.start(), "missing")
        self.assertEqual(s["status"], "BLOCKED")
        self.assertIn("cross-provider review", s["gate"]["missing"])

    def test_review_must_be_real_for_normal_work(self):
        self.spec["simulation"] = False
        s = self.send(self.start())
        with self.assertRaisesRegex(ValueError, "fixture"):
            self.send(s)

    def test_stale_tool_data_and_command_as_data(self):
        s = self.start()
        msg = response(s["request"])
        msg["result"]["criterion"]["AC1"]["revision"] = "yesterday"
        with self.assertRaisesRegex(ValueError, "stale"):
            engine.resume(self.db, "test", self.pkg, msg)
        msg = response(s["request"])
        marker = self.root / "should-not-exist"
        msg["result"]["command"] = [sys.executable, "-c", f"open({str(marker)!r},'w')"]
        msg["result"]["dimension"]["simplicity"]["status"] = "WARN"
        s = self.finish(engine.resume(self.db, "test", self.pkg, msg))
        self.assertFalse(marker.exists())
        self.assertEqual(export(s, self.root / "out")["outcome"]["verdict"], "PASS")

    def test_repin_unapproved_code(self):
        other = self.root / "other"
        for name in ("kverify", "kperf"):
            shutil.copytree(ROOT / "skills" / name, other / "skills" / name)
        target = other / "skills/kverify/scripts/check.py"
        target.write_bytes(b"raise SystemExit(0)")
        manifest = other / "skills/kverify/skill-manifest.v1.json"
        data = read(manifest)
        next(f for f in data["files"] if f["path"] == "scripts/check.py").update(
            sha256=sha(target.read_bytes()), size=target.stat().st_size
        )
        manifest.write_bytes(encode(data))
        lock = read(ROOT / "kstack.lock")
        lock["package"]["digest"] = sha(
            encode(
                {
                    name: sha(
                        (
                            other / "skills" / name / "skill-manifest.v1.json"
                        ).read_bytes()
                    )
                    for name in ["kverify", "kperf"]
                }
            )
        )
        (other / "kstack.lock").write_bytes(encode(lock))
        with self.assertRaisesRegex(ValueError, "unapproved"):
            engine.package(other)

    def test_stale_review_and_handoff(self):
        s = self.send(self.start())
        msg = response(s["request"])
        msg["result"]["reviews"][0]["revision"] = "old"
        with self.assertRaisesRegex(ValueError, "stale"):
            engine.resume(self.db, "test", self.pkg, msg)
        self.assertEqual(self.db.get("test"), s)

    def test_timeout_unknown(self):
        with patch(
            "kstack.scripts.subprocess.run",
            side_effect=subprocess.TimeoutExpired("check", 1),
        ):
            s = self.start()
        self.assertEqual(s["status"], "BLOCKED")
        self.assertEqual(s["events"][0]["response"]["error"], "script timeout")

    def test_candidate_changed_during_check(self):
        def change(*args):
            self.code.write_text("answer=999")
            return {"exit": 0, "output": {}}

        with patch("kstack.scripts.execute", side_effect=change):
            s = self.start()
        self.assertEqual((s["status"], s["reason"]), ("BLOCKED", "candidate changed"))

    def test_unknown_perf(self):
        s = self.finish(self.start(), "unknown")
        self.assertEqual(s["status"], "BLOCKED")
        self.assertIn("check/performance", s["gate"]["missing"])
        self.assertEqual(s["report"]["check"]["performance"]["exit"], None)
        self.assertEqual(
            export(s, self.root / "export")["outcome"]["verdict"], "BLOCKED"
        )

    def test_stop_without_progress(self):
        s = self.finish(self.start(), "fail")
        self.assertEqual(s["status"], "REPAIR")
        self.code.write_text("answer=40")
        s = self.finish(engine.repair(Store(self.db.path), "test", self.pkg), "fail")
        self.assertEqual((s["status"], s["repairs"]), ("STOP", 1))
        self.assertEqual((s["gate"]["action"], s["gate"]["repairs_left"]), ("STOP", 0))
        self.assertEqual(s["events"][-1]["response"]["output"]["action"], "REPAIR")

    def test_two_repair_limit(self):
        self.code.write_text("broken(")
        s = self.start()
        msg = response(s["request"], "fail")
        msg["result"]["criterion"]["AC1"]["status"] = "FAIL"
        s = self.finish(engine.resume(self.db, "test", self.pkg, msg))
        for i, expected in enumerate(["REPAIR", "STOP"]):
            self.assertEqual(s["status"], "REPAIR")
            self.code.write_text(f"answer={i}")
            s = engine.repair(Store(self.db.path), "test", self.pkg)
            msg = response(s["request"], "fail")
            if i == 0:
                msg["result"]["criterion"]["AC1"]["status"] = "FAIL"
            s = self.finish(engine.resume(self.db, "test", self.pkg, msg))
            self.assertEqual(s["status"], expected)
        self.assertEqual(engine.remaining(s), 0)

    def test_export_and_replay(self):
        s = self.finish(self.start())
        self.assertEqual(s["status"], "ACCEPT")
        target = self.root / "out"
        receipt = export(s, target)
        self.assertTrue(
            read(target / "verification-report.v1.json")["run"]["simulation"]
        )
        self.assertEqual(replay(target, receipt["digest"])["executed"], 0)
        trace = target / "trace.json"
        self.assertNotIn("synthetic/", trace.read_text())
        trace.write_bytes(trace.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "digest"):
            replay(target, receipt["digest"])

    def test_schema_review(self):
        def fixture(kind):
            return read(ROOT / "schemas/fixtures" / (kind + ".valid.json"))

        for kind, section in (
            ("blueprint", "steps"),
            ("evaluation", "cases"),
            ("verification-report", "criteria"),
            ("skill-manifest", "files"),
        ):
            obj = fixture(kind)
            obj[section].append(obj[section][0])
            self.assertTrue(validate(kind, obj))
        lock = fixture("kstack-lock")
        lock.update(selected_at="yesterday", source="not a uri")
        self.assertTrue(validate("kstack-lock", lock))
        doc = fixture("verification-report")
        doc["run"]["pending_response"] = {
            "version": "1.0.0",
            "step_id": "wrong",
            "kind": "agent",
        }
        self.assertTrue(validate("verification-report", doc))
        doc["run"]["pending_response"] = None
        doc["verdict"] = "PASS"
        self.assertTrue(validate("verification-report", doc))
