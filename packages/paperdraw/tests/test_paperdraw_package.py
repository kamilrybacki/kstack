"""Offline checks for packages/paperdraw: the pin, the licences, kstack's model wiring and the installer rules."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1]
UP = PKG / "upstream"
REPO = PKG.parents[1]


def run_manifest(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(PKG / "manifest.py"), *args], capture_output=True, text=True)


def load_installed(tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Import installed.py next to the real upstream interface/ with an isolated HOME; print the result as JSON."""
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2]);"
        "import installed; print(json.dumps({'families': {k: v.__name__ for k, v in installed.FAMILIES.items()},"
        "'claude_model': installed.claude_code.MODEL, 'claude_places': installed.claude_code.PLACES,"
        "'gpt_model': getattr(sys.modules.get('codex'), 'MODEL', None)}))"
    )
    base = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CONFIG_HOME": str(tmp_path / "cfg"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-I", "-c", code, str(UP / "interface"), str(PKG)],
                          capture_output=True, text=True, env={**base, **env})


def test_tree_matches_manifest():
    r = run_manifest()
    assert r.returncode == 0, r.stdout + r.stderr


def test_manifest_detects_drift(tmp_path):
    copy = tmp_path / "pkg"
    copy.mkdir()
    (copy / "manifest.py").write_text((PKG / "manifest.py").read_text())
    (copy / "MANIFEST.sha256").write_text((PKG / "MANIFEST.sha256").read_text())
    (copy / "upstream").mkdir()
    r = subprocess.run([sys.executable, str(copy / "manifest.py")], capture_output=True, text=True)
    assert r.returncode == 1


def test_pin_record():
    pin = json.loads((PKG / "UPSTREAM.json").read_text())
    assert re.fullmatch(r"[0-9a-f]{40}", pin["commit"])
    assert pin["license"] == "Apache-2.0"
    assert not (UP / "CLAUDE.md").exists()


def test_licence_files_present():
    assert "Apache License" in (UP / "LICENSE").read_text()
    assert list((UP / "fonts").glob("*-OFL.txt"))
    notice = (PKG / "NOTICE.md").read_text()
    for needle in ("Apache-2.0", "CC BY 4.0", "OFL", "AGPL", "Not vendored"):
        assert needle in notice


def test_pymupdf_is_not_vendored():
    assert not [p for p in UP.rglob("*") if p.is_dir() and p.name.lower() in {"fitz", "pymupdf"}]
    assert "pymupdf" in (UP / "requirements.txt").read_text().lower()


def test_defaults_are_cheap(tmp_path):
    r = load_installed(tmp_path)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["families"] == {"claude": "claude_code"}
    assert (out["claude_model"], out["claude_places"], out["gpt_model"]) == ("sonnet", 1, None)


def test_env_overrides(tmp_path):
    r = load_installed(tmp_path, KSTACK_PAPERDRAW_FAMILIES="both", KSTACK_PAPERDRAW_CLAUDE_MODEL="opus",
                       KSTACK_PAPERDRAW_PLACES="2")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["families"] == {"claude": "claude_code", "gpt": "codex"}
    assert (out["claude_model"], out["claude_places"], out["gpt_model"]) == ("opus", 2, "gpt-6.3-terra")


def test_env_file_is_read(tmp_path):
    cfg = tmp_path / "cfg" / "kstack"
    cfg.mkdir(parents=True)
    (cfg / "env").write_text("KSTACK_PAPERDRAW_PLACES=3\n")
    lib = tmp_path / "data" / "kstack" / "lib"
    lib.mkdir(parents=True)
    (lib / "kstack_env.py").write_text((REPO / "scripts" / "lib" / "kstack_env.py").read_text())
    r = load_installed(tmp_path)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["claude_places"] == 3


@pytest.mark.parametrize("key,value", [
    ("KSTACK_PAPERDRAW_PLACES", "0"), ("KSTACK_PAPERDRAW_PLACES", "5"), ("KSTACK_PAPERDRAW_PLACES", "two"),
    ("KSTACK_PAPERDRAW_FAMILIES", "gemini"), ("KSTACK_PAPERDRAW_FAMILIES", "claude,claude"),
    ("KSTACK_PAPERDRAW_CLAUDE_MODEL", "opus; rm -rf /"), ("KSTACK_PAPERDRAW_CLAUDE_MODEL", "$(id)"),
])
def test_bad_values_are_refused(tmp_path, key, value):
    r = load_installed(tmp_path, **{key: value})
    assert r.returncode != 0
    assert "ValueError" in r.stderr


def test_installer_never_touches_skill_dirs():
    for f in (PKG / "install.sh", PKG / "bin" / "paperdraw", PKG / "installed.py"):
        text = "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith(("#", '"""')))
        assert ".claude/skills" not in text and ".codex/skills" not in text, f.name


def test_scripts_are_valid_and_executable():
    for f in (PKG / "install.sh", PKG / "bin" / "paperdraw"):
        assert os.access(f, os.X_OK), f.name
        assert subprocess.run(["bash", "-n", str(f)]).returncode == 0, f.name


def test_launcher_paths(tmp_path):
    home = tmp_path / "pd"
    (home / "bin").mkdir(parents=True)
    (home / "bin" / "paperdraw").write_text((PKG / "bin" / "paperdraw").read_text())
    (home / "bin" / "paperdraw").chmod(0o755)
    out = subprocess.run([str(home / "bin" / "paperdraw"), "skill"], capture_output=True, text=True)
    assert out.stdout.strip() == str(home / "SKILL.md")
    assert subprocess.run([str(home / "bin" / "paperdraw"), "bogus"], capture_output=True).returncode == 2


def test_package_has_no_site_values():
    own = [PKG / n for n in ("install.sh", "installed.py", "manifest.py", "README.md", "NOTICE.md", "bin/paperdraw")]
    for f in own:
        assert not re.search(r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\.\d+\b|" + "lw" + "-main", f.read_text()), f.name
