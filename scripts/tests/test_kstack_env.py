"""Tests for the shared kstack config loader (scripts/lib/kstack_env.py)."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import kstack_env  # noqa: E402


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    for key in ("KSTACK_SPLICEDOCK_URL", "KSTACK_MAIN_HOST", "SPLICEDOCK_MCP_URL", "KSTACK_HERDR_MCP_JS", "KSTACK_HERDR_HC", "KSTACK_HERDR_APP", "KSTACK_NODE", "KSTACK_SPLICEDOCK_PROFILE_AGY", "SPLICEDOCK_MCP_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "kstack" / "env"
    path.parent.mkdir()
    return path


def test_config_path_follows_xdg(cfg):
    assert kstack_env.config_path() == cfg


def test_parse_file_skips_comments_blanks_and_strips_quotes(cfg):
    cfg.write_text('# comment\n\nKSTACK_MAIN_HOST=main-host\nexport KSTACK_SPLICEDOCK_URL="https://s.example.invalid/mcp"\nBAD LINE\n')
    assert kstack_env.load_file() == {
        "KSTACK_MAIN_HOST": "main-host",
        "KSTACK_SPLICEDOCK_URL": "https://s.example.invalid/mcp",
    }


def test_env_wins_over_file(cfg, monkeypatch):
    cfg.write_text("KSTACK_MAIN_HOST=from-file\n")
    monkeypatch.setenv("KSTACK_MAIN_HOST", "from-env")
    assert kstack_env.get("KSTACK_MAIN_HOST") == "from-env"


def test_file_used_when_env_missing(cfg):
    cfg.write_text("KSTACK_MAIN_HOST=from-file\n")
    assert kstack_env.get("KSTACK_MAIN_HOST") == "from-file"


def test_missing_optional_returns_none(cfg):
    assert kstack_env.get("KSTACK_MAIN_HOST", required=False) is None


def test_missing_file_is_fine_for_optional(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "nowhere"))
    monkeypatch.delenv("KSTACK_MAIN_HOST", raising=False)
    assert kstack_env.get("KSTACK_MAIN_HOST", required=False) is None


def test_missing_required_names_key_and_file(cfg):
    with pytest.raises(kstack_env.MissingConfig) as err:
        kstack_env.get("KSTACK_SPLICEDOCK_URL")
    msg = str(err.value)
    assert "KSTACK_SPLICEDOCK_URL" in msg and str(cfg) in msg


def test_empty_value_counts_as_missing(cfg, monkeypatch):
    monkeypatch.setenv("KSTACK_MAIN_HOST", "  ")
    assert kstack_env.get("KSTACK_MAIN_HOST", required=False) is None


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_loader(name, loader=None)
    from importlib.machinery import SourceFileLoader
    loader = SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_claude_home_url_from_kstack_url(cfg):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    assert mod.splicedock_url() == "https://s.example.invalid/mcp?profile=workspace"


def test_claude_home_local_override_wins(cfg):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\nSPLICEDOCK_MCP_URL=http://localhost:8788/mcp?profile=default\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    assert mod.splicedock_url() == "http://localhost:8788/mcp?profile=default"


def test_render_mcp_fills_placeholder(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    src = tmp_path / "mcp.jsonc"
    src.write_text((ROOT / ".rulesync" / "mcp.jsonc").read_text())
    assert mod.render_mcp(str(src), "claudecode") == 0
    out = src.read_text()
    assert "${KSTACK_SPLICEDOCK_URL}" not in out
    assert "profile=operator" not in out
    assert "https://s.example.invalid/mcp?profile=workspace" in out


def _render(mod, tmp_path, target):
    import json, re
    src = tmp_path / f"mcp-{target}.jsonc"
    src.write_text((ROOT / ".rulesync" / "mcp.jsonc").read_text())
    assert mod.render_mcp(str(src), target) == 0
    body = re.sub(r"^\s*//.*$", "", src.read_text(), flags=re.M)
    return json.loads(body)


def test_render_mcp_codex_splicedock_required(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    sd = _render(mod, tmp_path, "codexcli")["mcpServers"]["splicedock"]
    assert sd == {"type": "http", "url": "https://s.example.invalid/mcp?profile=workspace", "required": True,
                  "startup_timeout_sec": 30, "bearer_token_env_var": "SPLICEDOCK_MCP_TOKEN"}
    cl = _render(mod, tmp_path, "claudecode")["mcpServers"]["splicedock"]
    assert "required" not in cl and cl["headersHelper"] == "splicedock-headers"


def test_render_mcp_herdr_from_env(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n"
                   "KSTACK_HERDR_MCP_JS=/home/example/herdr-mcp/dist/index.js\nKSTACK_HERDR_HC=/home/example/.local/bin/hc\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    herdr = _render(mod, tmp_path, "claudecode")["mcpServers"]["herdr"]
    assert herdr == {"type": "stdio", "command": "node", "args": ["/home/example/herdr-mcp/dist/index.js"],
                     "env": {"HERDR_MCP_HC": "/home/example/.local/bin/hc"}}


def test_render_mcp_herdr_app_pinned(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n"
                   "KSTACK_HERDR_MCP_JS=/home/example/herdr-mcp/dist/index.js\n"
                   "KSTACK_HERDR_HC=/home/example/.local/bin/hc\nKSTACK_HERDR_APP=/home/example/.local/bin/herdr-app\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    herdr = _render(mod, tmp_path, "codexcli")["mcpServers"]["herdr"]
    assert herdr["env"] == {"HERDR_MCP_HC": "/home/example/.local/bin/hc",
                            "HERDR_MCP_APP": "/home/example/.local/bin/herdr-app"}


def test_render_mcp_herdr_omitted_when_unset(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    out = _render(mod, tmp_path, "codexcli")
    assert "herdr" not in out["mcpServers"]
    assert "${" not in json_dump(out)


def json_dump(obj):
    import json
    return json.dumps(obj)


def test_headers_edge_host_from_config(cfg, monkeypatch, capsys):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    monkeypatch.setenv("SPLICEDOCK_MCP_TOKEN", "tok")
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", "https://s.example.invalid/mcp?profile=workspace")
    mod = _load_script("splicedock_headers", ROOT / "splicedock" / "splicedock-headers")
    assert mod.main() == 0
    assert "Bearer tok" in capsys.readouterr().out


def test_headers_refuses_other_host(cfg, monkeypatch):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    monkeypatch.setenv("SPLICEDOCK_MCP_TOKEN", "tok")
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", "https://evil.example.invalid/mcp")
    mod = _load_script("splicedock_headers", ROOT / "splicedock" / "splicedock-headers")
    assert mod.main() == 1


def test_headers_refuses_when_unconfigured(cfg, monkeypatch):
    monkeypatch.setenv("SPLICEDOCK_MCP_TOKEN", "tok")
    monkeypatch.setenv("CLAUDE_CODE_MCP_SERVER_URL", "https://s.example.invalid/mcp")
    mod = _load_script("splicedock_headers", ROOT / "splicedock" / "splicedock-headers")
    assert mod.main() == 1


def test_render_mcp_opencode_workspace_with_token_file(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    sd = _render(mod, tmp_path, "opencode")["mcpServers"]["splicedock"]
    assert sd == {"type": "http", "url": "https://s.example.invalid/mcp?profile=workspace",
                  "headers": {"Authorization": "Bearer {file:~/.config/splicedock/token}"}}


def test_render_mcp_opencode_local_url_sends_no_token(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\nSPLICEDOCK_MCP_URL=http://localhost:8788/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    sd = _render(mod, tmp_path, "opencode")["mcpServers"]["splicedock"]
    assert sd == {"type": "http", "url": "http://localhost:8788/mcp"}


def test_render_mcp_agy_uses_stdio_bridge(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    sd = _render(mod, tmp_path, "antigravity-cli")["mcpServers"]["splicedock"]
    assert sd["type"] == "stdio"
    assert sd["command"].endswith("splicedock-stdio")
    assert sd["args"] == ["https://s.example.invalid/mcp?profile=workspace"]


def test_render_mcp_agy_profile_override(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\nKSTACK_SPLICEDOCK_PROFILE_AGY=deepseek-ro\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    sd = _render(mod, tmp_path, "antigravity-cli")["mcpServers"]["splicedock"]
    assert sd["args"] == ["https://s.example.invalid/mcp?profile=deepseek-ro"]


def test_render_mcp_agy_rejects_bad_profile(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\nKSTACK_SPLICEDOCK_PROFILE_AGY=a&b\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    with pytest.raises(SystemExit):
        _render(mod, tmp_path, "antigravity-cli")


def test_render_mcp_new_targets_keep_herdr_stdio(cfg, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\nKSTACK_HERDR_MCP_JS=/home/example/h/index.js\n")
    mod = _load_script("claude_home", ROOT / "scripts" / "claude-home.py")
    for target in ("opencode", "antigravity-cli"):
        herdr = _render(mod, tmp_path, target)["mcpServers"]["herdr"]
        assert herdr == {"type": "stdio", "command": "node", "args": ["/home/example/h/index.js"]}


def _stdio(cfg, monkeypatch, tmp_path, url):
    calls = []
    mod = _load_script("splicedock_stdio", ROOT / "splicedock" / "splicedock-stdio")
    monkeypatch.setattr(mod.os, "execvpe", lambda f, argv, env: calls.append((argv, env)))
    monkeypatch.setattr(sys, "argv", ["splicedock-stdio", url])
    rc = mod.main()
    return rc, calls


def test_stdio_workspace_token_goes_to_env_not_argv(cfg, monkeypatch, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    (tmp_path / "splicedock").mkdir()
    (tmp_path / "splicedock" / "token").write_text("tok\n")
    rc, calls = _stdio(cfg, monkeypatch, tmp_path, "https://s.example.invalid/mcp?profile=workspace")
    assert rc is None or rc == 0
    argv, env = calls[0]
    assert "tok" not in " ".join(argv)
    assert env["SPLICEDOCK_AUTH"] == "Bearer tok"
    assert "Authorization:${SPLICEDOCK_AUTH}" in argv
    assert any(a.startswith("mcp-remote@") for a in argv)


def test_stdio_restricted_profile_never_falls_back(cfg, monkeypatch, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    (tmp_path / "splicedock").mkdir()
    (tmp_path / "splicedock" / "token").write_text("tok\n")
    monkeypatch.setenv("SPLICEDOCK_MCP_TOKEN", "tok")
    rc, calls = _stdio(cfg, monkeypatch, tmp_path, "https://s.example.invalid/mcp?profile=deepseek-ro")
    assert rc == 1 and calls == []


def test_stdio_profile_token_file_used(cfg, monkeypatch, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    (tmp_path / "splicedock").mkdir()
    (tmp_path / "splicedock" / "token-deepseek-ro").write_text("ro\n")
    rc, calls = _stdio(cfg, monkeypatch, tmp_path, "https://s.example.invalid/mcp?profile=deepseek-ro")
    assert calls[0][1]["SPLICEDOCK_AUTH"] == "Bearer ro"


def test_stdio_refuses_other_host(cfg, monkeypatch, tmp_path):
    cfg.write_text("KSTACK_SPLICEDOCK_URL=https://s.example.invalid/mcp\n")
    monkeypatch.setenv("SPLICEDOCK_MCP_TOKEN", "tok")
    rc, calls = _stdio(cfg, monkeypatch, tmp_path, "https://evil.example.invalid/mcp?profile=workspace")
    assert rc == 1 and calls == []
