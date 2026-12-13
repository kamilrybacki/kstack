try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Review(unittest.TestCase):
    def test_build_review(self):
        skill = Path("skills/kvisual-review")
        contract = skill / "references/implementation.json"
        data = json.loads(contract.read_text(encoding="utf-8"))
        data.pop("choices")
        data.pop("scenarios")
        data.update(verdict="accept", choice=None, notes=[])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "decision.json"
            for change, code in [
                ({}, 0),
                ({"stage": "prototype"}, 2),
                ({"revision": "previous"}, 2),
                ({"baseline": {"revision": "r1", "variant": "cart"}}, 2),
                ({"verdict": "choose", "choice": "candidate"}, 2),
                ({"verdict": "revise"}, 2),
                ({"verdict": "unsure"}, 0),
                (
                    {
                        "verdict": "revise",
                        "notes": [
                            {
                                "scenario": "race",
                                "step": 2,
                                "variant": "candidate",
                                "text": "Missing message",
                            }
                        ],
                    },
                    0,
                ),
            ]:
                path.write_text(json.dumps({**data, **change}), encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, skill / "scripts/feedback.py", contract, path],
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.returncode, code, change)

    @unittest.skipUnless(
        sync_playwright, "install Playwright and Chrome for browser checks"
    )
    def test_browser(self):
        with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1250, "height": 920})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(Path("docs/examples/hitl/last-unit.html").resolve().as_uri())

            def click(s):
                page.locator("#" + s).click(timeout=3000)

            def stock(s):
                assert s in page.locator("#stock").inner_text(), page.locator(
                    "#stock"
                ).inner_text()

            assert page.locator("#download").is_disabled()
            for i in range(3):
                click("next")
            stock("Anna")
            click("next")
            stock("Bartek")
            page.locator("#note").fill("Zostaw możliwość ponowienia.")
            click("add")
            page.locator("#scenario").select_option("timeout")
            for i in range(5):
                click("next")
            stock("Bartek")
            page.locator("#scenario").select_option("cancel")
            for i in range(4):
                click("next")
            stock("Dostępna")
            click("cart")
            click("b0p")
            click("b0p")
            click("advance")
            click("advance")
            click("advance")
            stock("Dostępna")
            click("b1p")
            click("b1p")
            click("b1p")
            stock("Sprzedana")
            page.locator("#note").fill("Próba własna")
            click("add")
            click("reset")
            stock("Dostępna")
            page.locator('[value="checkout"]').last.click()
            with page.expect_download() as grab:
                click("download")
            dest = Path(tmp) / "out.json"
            grab.value.save_as(dest)
            out = json.loads(dest.read_text(encoding="utf8"))
            assert out["choice"] == "checkout" and out["notes"][0]["scenario"] == "race"
            subprocess.run(
                [
                    sys.executable,
                    "skills/kvisual-review/scripts/feedback.py",
                    "skills/kvisual-review/references/reservation.json",
                    str(dest),
                ],
                check=True,
            )
            assert out["notes"][1]["step"] == len(out["notes"][1]["trace"]) > 0
            for key, value in [("revision", "r0"), ("choice", "invalid")]:
                dest.write_text(json.dumps({**out, key: value}))
                assert (
                    subprocess.run(
                        [
                            sys.executable,
                            "skills/kvisual-review/scripts/feedback.py",
                            "skills/kvisual-review/references/reservation.json",
                            str(dest),
                        ],
                        capture_output=True,
                        check=False,
                    ).returncode
                    == 2
                )
            for width in [360, 768, 1280]:
                page.set_viewport_size({"width": width, "height": 820})
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
            page.set_viewport_size({"width": 360, "height": 800})
            page.locator("#scenario").select_option("race")
            page.locator("#mobileNext").focus()
            page.keyboard.press("Enter")
            stock("Anna")
            assert not errors, errors

            browser.close()
