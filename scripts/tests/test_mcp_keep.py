"""App-managed MCP servers survive a rulesync MCP generate (scripts/mcp_keep.py)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mcp_keep  # noqa: E402

TOML = """model = "x"

[mcp_servers.graft]
command = "graft"

[mcp_servers.node_repl]
command = 'C:\\app\\node_repl.exe'
env_vars = ["A"]

[mcp_servers.node_repl.env]
X = "1"

[projects."/home/example"]
trust_level = "trusted"
"""


def test_kept_names_parses_list_and_filters_target(tmp_path):
    p = tmp_path / "list.txt"
    p.write_text("# c\ncodexcli node_repl  # app\n\nclaudecode other\n")
    assert mcp_keep.kept_names("codexcli", p) == ["node_repl"]
    assert mcp_keep.kept_names("claudecode", p) == ["other"]


def test_kept_names_rejects_bad_line(tmp_path):
    p = tmp_path / "list.txt"
    p.write_text("codexcli\n")
    with pytest.raises(SystemExit):
        mcp_keep.kept_names("codexcli", p)


def test_overlap_with_mcp_jsonc_fails(tmp_path):
    j = tmp_path / "mcp.jsonc"
    j.write_text('{"mcpServers": {\n  "node_repl": {"command": "x"}\n}}\n')
    with pytest.raises(SystemExit):
        mcp_keep.check_no_overlap(["node_repl"], j)
    mcp_keep.check_no_overlap(["other"], j)


def test_toml_split_takes_server_and_subtables_verbatim():
    rest, kept = mcp_keep.toml_split(TOML, ["node_repl"])
    assert "[mcp_servers.node_repl]" in kept and "[mcp_servers.node_repl.env]" in kept
    assert "node_repl" not in rest
    assert "[mcp_servers.graft]" in rest and '[projects."/home/example"]' in rest


def test_toml_split_quoted_header():
    _, kept = mcp_keep.toml_split('[mcp_servers."node_repl"]\ncommand = "x"\n', ["node_repl"])
    assert "command" in kept


def test_toml_restore_appends_when_missing_and_is_idempotent():
    rest, kept = mcp_keep.toml_split(TOML, ["node_repl"])
    restored = mcp_keep.toml_restore(rest, kept, ["node_repl"])
    assert mcp_keep.toml_present(restored) == {"graft", "node_repl"}
    assert mcp_keep.toml_restore(restored, kept, ["node_repl"]) == restored


def test_toml_restore_noop_without_saved():
    assert mcp_keep.toml_restore("a = 1\n", "", ["node_repl"]) == "a = 1\n"


def test_json_split_and_restore():
    text = json.dumps({"projects": {}, "mcpServers": {"graft": {}, "app": {"command": "x"}}})
    rest, kept = mcp_keep.json_split(text, ["app"])
    assert rest["mcpServers"] == {"graft": {}} and kept == {"app": {"command": "x"}}
    restored = json.loads(mcp_keep.json_restore(json.dumps(rest), kept))
    assert restored["mcpServers"] == {"graft": {}, "app": {"command": "x"}}
    assert restored["projects"] == {}


def test_committed_list_has_codex_node_repl_and_no_overlap():
    assert "node_repl" in mcp_keep.kept_names("codexcli")
    mcp_keep.check_no_overlap(mcp_keep.kept_names("codexcli"))


def test_toml_restore_matches_file_eol():
    crlf = TOML.replace("\n", "\r\n")
    rest, kept = mcp_keep.toml_split(crlf, ["node_repl"])
    lf_rest = rest.replace("\r\n", "\n")
    out = mcp_keep.toml_restore(lf_rest, kept, ["node_repl"])
    assert "\r" not in out and "node_repl" in out
    out2 = mcp_keep.toml_restore(rest, kept.replace("\r\n", "\n"), ["node_repl"])
    assert "\n" not in out2.replace("\r\n", "")


def test_cli_strip_and_restore_keep_bytes(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_bytes(TOML.replace("\n", "\r\n").encode())
    out = tmp_path / "stripped.toml"
    assert mcp_keep.main(["strip", "codexcli", str(cfg), str(out)]) == 0
    assert b"\r\n" in out.read_bytes() and b"node_repl" not in out.read_bytes()
    saved = tmp_path / "kept"
    mcp_keep.main(["extract", "codexcli", str(cfg), str(saved)])
    before = saved.read_bytes()
    cfg.write_bytes(out.read_bytes())
    mcp_keep.main(["restore", "codexcli", str(cfg), str(saved)])
    assert before.rstrip() in cfg.read_bytes() and cfg.read_bytes().count(b"\n") == cfg.read_bytes().count(b"\r\n")


def test_mcp_generate_aborts_when_render_fails(tmp_path):
    """No KSTACK_SPLICEDOCK_URL: render-mcp fails, so rulesync must never run."""
    import os
    import subprocess
    root = Path(__file__).resolve().parents[2]
    marker = tmp_path / "rulesync-ran"
    fake = tmp_path / "rulesync"
    fake.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    fake.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KSTACK_", "SPLICEDOCK_"))}
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "cfg"), RS=str(fake),
               HOME_DIR=str(tmp_path))
    r = subprocess.run(["bash", "-c", ". scripts/lib/stage-mcp.sh && mcp_generate codexcli"],
                       cwd=root, env=env, capture_output=True, text=True)
    assert r.returncode != 0
    assert not marker.exists()


@pytest.mark.skipif(sys.platform == 'win32', reason='bash on a Windows runner is the WSL stub; shebang shims need a POSIX shell')
def test_native_path_converts_only_on_msys(tmp_path):
    import os
    import subprocess
    ROOT = Path(__file__).resolve().parents[2]
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "uname").write_text("#!/bin/sh\necho MINGW64_NT-10.0\n")
    (shim / "cygpath").write_text("#!/bin/sh\nprintf '%s\\n' 'C:\\Users\\example\\.codex'\n")
    for f in shim.iterdir():
        f.chmod(0o755)
    cmd = '. scripts/lib/stage-mcp.sh && native_path /c/Users/example/.codex'
    env = {**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"}
    win = subprocess.run(["bash", "-c", cmd], cwd=ROOT, env=env, capture_output=True, text=True)
    assert win.stdout.strip() == "C:\\Users\\example\\.codex"
    nix = subprocess.run(["bash", "-c", cmd], cwd=ROOT, capture_output=True, text=True)
    assert nix.stdout.strip() == "/c/Users/example/.codex"


@pytest.mark.skipif(sys.platform == 'win32', reason='bash on a Windows runner is the WSL stub; shebang shims need a POSIX shell')
def test_host_tools_reads_python_and_node_from_env_file(tmp_path):
    import os
    import subprocess
    root = Path(__file__).resolve().parents[2]
    cfg = tmp_path / "cfg" / "kstack"
    cfg.mkdir(parents=True)
    py = tmp_path / "py"
    py.write_text("#!/bin/sh\necho fake-python \"$@\"\n")
    py.chmod(0o755)
    (cfg / "env").write_text(f"KSTACK_PYTHON={py}\r\nKSTACK_NODE_DIR=/opt/example-node\r\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("KSTACK_")}
    env.update(XDG_CONFIG_HOME=str(tmp_path / "cfg"))
    r = subprocess.run(["bash", "-c", '. scripts/lib/host-tools.sh && python3 hi && echo "$PATH"'],
                       cwd=root, env=env, capture_output=True, text=True)
    out = r.stdout.splitlines()
    assert out[0] == "fake-python hi"
    assert "/opt/example-node" in out[1].split(":")
