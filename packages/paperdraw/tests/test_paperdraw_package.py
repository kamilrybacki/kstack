"""The pinned download, the licences, the model settings and the installer. Only the download needs the network."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]
sys.path.insert(0, str(PKG))
import upstream  # noqa: E402


@pytest.fixture(scope="session")
def tree(tmp_path_factory) -> Path:
    """PaperDraw as install.sh gets it."""
    folder = tmp_path_factory.mktemp("upstream")
    r = subprocess.run([sys.executable, str(PKG / "upstream.py"), str(folder)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return folder


def load_installed(tree: Path, tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Import installed.py next to the real interface/ with an isolated HOME; print the result as JSON."""
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2]);"
        "import installed; print(json.dumps({'families': {k: v.__name__ for k, v in installed.FAMILIES.items()},"
        "'claude_model': installed.claude_code.MODEL, 'claude_places': installed.claude_code.PLACES,"
        "'gpt_model': getattr(sys.modules.get('codex'), 'MODEL', None)}))"
    )
    base = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_CONFIG_HOME": str(tmp_path / "cfg"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-I", "-B", "-c", code, str(tree / "interface"), str(PKG)],
                          capture_output=True, text=True, env={**base, **env})


def archive(**files: str | None) -> bytes:
    """Like GitHub's: one folder around everything. A file without text is a link."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            member = tarfile.TarInfo(f"PaperDraw-abc/{name}")
            if text is None:
                member.type, member.linkname = tarfile.SYMTYPE, "/etc/passwd"
            else:
                member.size = len(text)
            tar.addfile(member, io.BytesIO((text or "").encode()))
    return out.getvalue()


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    """upstream.py with its own manifest and an archive from here instead of GitHub."""
    monkeypatch.setattr(upstream, "MANIFEST", tmp_path / "MANIFEST.sha256")

    def run(*args: str, **files: str | None) -> str | None:
        monkeypatch.setattr(upstream, "download", lambda: archive(**files))
        return upstream.main([str(tmp_path / "out"), *args])

    return run


def test_download_writes_only_what_the_manifest_knows(tmp_path, fake):
    assert fake("--write", LICENSE="a", README="b") is None
    assert (tmp_path / "out" / "LICENSE").read_text() == "a"
    (tmp_path / "out" / "LICENSE").unlink()
    assert "README" in fake(LICENSE="a", README="changed")
    assert "README" in fake(LICENSE="a")
    assert "extra" in fake(LICENSE="a", README="b", extra="c")
    assert not (tmp_path / "out" / "LICENSE").exists()
    assert fake(LICENSE="a", README="b", **{"CLAUDE.md": None}) is None
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["LICENSE", "README"]


@pytest.mark.parametrize("files", [{"LICENSE": None}, {"../escape": "x"}, {"a/../../escape": "x"}])
def test_download_refuses_links_and_paths_outside(tmp_path, fake, files):
    assert "not a plain file" in fake("--write", **files)
    assert not (tmp_path / "out").exists() and not (tmp_path / "escape").exists()


def test_download_rejects_unknown_option():
    assert upstream.main(["out", "--wirte"]) == upstream.__doc__
    assert upstream.main([]) == upstream.__doc__


def test_pin_record():
    pin = json.loads((PKG / "UPSTREAM.json").read_text())
    assert re.fullmatch(r"[0-9a-f]{40}", pin["commit"])
    assert pin["license"] == "Apache-2.0"


def test_licence_files_present(tree):
    assert not (tree / "CLAUDE.md").exists()
    assert "Apache License" in (tree / "LICENSE").read_text()
    assert list((tree / "fonts").glob("*-OFL.txt"))
    assert "pymupdf" in (tree / "requirements.txt").read_text().lower()
    notice = (PKG / "NOTICE.md").read_text()
    for needle in ("Apache-2.0", "CC BY 4.0", "OFL", "AGPL"):
        assert needle in notice


def test_defaults_are_cheap(tree, tmp_path):
    r = load_installed(tree, tmp_path)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["families"] == {"claude": "claude_code"}
    assert (out["claude_model"], out["claude_places"], out["gpt_model"]) == ("sonnet", 1, None)


def test_env_overrides(tree, tmp_path):
    r = load_installed(tree, tmp_path, KSTACK_PAPERDRAW_FAMILIES="both", KSTACK_PAPERDRAW_CLAUDE_MODEL="opus",
                       KSTACK_PAPERDRAW_PLACES="2")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["families"] == {"claude": "claude_code", "gpt": "codex"}
    assert (out["claude_model"], out["claude_places"], out["gpt_model"]) == ("opus", 2, "gpt-6.3-terra")


def test_env_file_is_read(tree, tmp_path):
    cfg = tmp_path / "cfg" / "kstack"
    cfg.mkdir(parents=True)
    (cfg / "env").write_text(
        "# KSTACK_PAPERDRAW_PLACES=4\n\nexport KSTACK_PAPERDRAW_PLACES = 3\nKSTACK_PAPERDRAW_CLAUDE_MODEL='opus'\n")
    r = load_installed(tree, tmp_path)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert (out["claude_places"], out["claude_model"]) == (3, "opus")


@pytest.mark.parametrize("key,value", [
    ("KSTACK_PAPERDRAW_PLACES", "0"), ("KSTACK_PAPERDRAW_PLACES", "5"), ("KSTACK_PAPERDRAW_PLACES", "two"),
    ("KSTACK_PAPERDRAW_FAMILIES", "gemini"), ("KSTACK_PAPERDRAW_FAMILIES", "claude,claude"),
    ("KSTACK_PAPERDRAW_CLAUDE_MODEL", "opus; rm -rf /"), ("KSTACK_PAPERDRAW_CLAUDE_MODEL", "$(id)"),
])
def test_bad_values_are_refused(tree, tmp_path, key, value):
    r = load_installed(tree, tmp_path, **{key: value})
    assert r.returncode != 0
    assert "ValueError" in r.stderr


def test_gpt_only_ignores_obsolete_claude_model(tree, tmp_path):
    r = load_installed(tree, tmp_path, KSTACK_PAPERDRAW_FAMILIES="gpt", KSTACK_PAPERDRAW_CLAUDE_MODEL="not a model!")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["families"] == {"gpt": "codex"}


def run_install(tmp_path: Path, dest: Path, bin_dir: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "KSTACK_PAPERDRAW_HOME": str(dest),
           "KSTACK_BIN_DIR": str(bin_dir or tmp_path / "bin"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(["bash", str(PKG / "install.sh")], capture_output=True, text=True, env=env)


def test_installer_refuses_unowned_nonempty_dest(tmp_path):
    dest = tmp_path / "work"
    dest.mkdir()
    (dest / "precious.txt").write_text("keep")
    r = run_install(tmp_path, dest)
    assert r.returncode == 1 and ".kstack-paperdraw" in r.stderr
    assert (dest / "precious.txt").read_text() == "keep"


def test_installer_refuses_symlinked_dest(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    r = run_install(tmp_path, link)
    assert r.returncode == 1 and "symlink" in r.stderr
    assert not list(real.iterdir())


def test_installer_refuses_dest_inside_checkout(tmp_path):
    r = run_install(tmp_path, REPO / "packages" / "paperdraw" / "inplace")
    assert r.returncode == 1 and "checkout" in r.stderr
    assert not (REPO / "packages" / "paperdraw" / "inplace").exists()


def test_installer_refuses_foreign_launcher(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "paperdraw").write_text("#!/bin/sh\n")
    r = run_install(tmp_path, tmp_path / "pd", bin_dir)
    assert r.returncode == 1 and "not a paperdraw link" in r.stderr
    assert (bin_dir / "paperdraw").read_text() == "#!/bin/sh\n"
    assert not (tmp_path / "pd").exists()


def test_installer_refuses_link_to_unmarked_launcher(tmp_path):
    other = tmp_path / "other" / "bin"
    other.mkdir(parents=True)
    (other / "paperdraw").write_text("#!/bin/sh\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "paperdraw").symlink_to(other / "paperdraw")
    r = run_install(tmp_path, tmp_path / "pd", bin_dir)
    assert r.returncode == 1 and "not a paperdraw link" in r.stderr


def test_check_rejects_extra_arguments(tmp_path):
    home = tmp_path / "pd"
    (home / "bin").mkdir(parents=True)
    (home / "bin" / "paperdraw").write_text((PKG / "bin" / "paperdraw").read_text())
    (home / "bin" / "paperdraw").chmod(0o755)
    r = subprocess.run([str(home / "bin" / "paperdraw"), "check", "--help"], capture_output=True, text=True)
    assert r.returncode == 2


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
    own = [PKG / n for n in ("install.sh", "installed.py", "upstream.py", "README.md", "NOTICE.md", "bin/paperdraw")]
    for f in own:
        assert not re.search(r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\.\d+\b|" + "lw" + "-main", f.read_text()), f.name
