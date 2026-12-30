"""What holds for the repository as a whole."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = [ROOT / name for name in subprocess.run(
    ["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True, text=True).stdout.split("\0") if name]
# In pieces, so that this file does not contain what it forbids.
SITE = ("lw" + "-main", "dpdns" + ".org", "kamilandrzej" + "rybacki.", "192" + ".168.0.")
LINK = re.compile(r"\]\(([^)\s#]+)")


def test_no_real_addresses():
    """Examples use main-host, *.example.invalid and 10.0.0.x."""
    found = []
    for path in FILES:
        text = path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""
        found += [f"{path.relative_to(ROOT)}: {word}" for word in SITE if word in text]
    assert not found


def test_links_lead_somewhere():
    dead = []
    for path in FILES:
        if path.suffix == ".md" and path.is_file():
            for target in LINK.findall(path.read_text(encoding="utf-8")):
                if ":" not in target and not (path.parent / target).exists():
                    dead.append(f"{path.relative_to(ROOT)}: {target}")
    assert not dead


def test_the_list_of_skills_is_complete():
    listed = set(re.findall(r"\]\(skills/([^/]+)/SKILL\.md\)", (ROOT / "runtime" / "README.md").read_text(encoding="utf-8")))
    assert listed == {path.parent.name for path in (ROOT / "runtime" / "skills").glob("*/SKILL.md")}


def test_the_rules_stay_on_one_page():
    assert len((ROOT / "RULES.md").read_text(encoding="utf-8").splitlines()) <= 60
