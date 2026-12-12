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
