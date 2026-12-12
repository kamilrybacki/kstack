#!/usr/bin/env python3
"""App-managed MCP servers: keep them across a rulesync MCP generate.

rulesync REPLACES each agent's MCP server set. Some servers are written by the
agent's own app (e.g. the Codex desktop app's node_repl), so kstack must keep
them instead of fighting the app. They are listed in config/mcp-app-managed.txt.

  mcp_keep.py names    <target>                     kept names for target, one per line
  mcp_keep.py extract  <target> <config> <saved>    write the kept servers found in config
  mcp_keep.py strip    <target> <config> <out>      copy config without the kept servers
  mcp_keep.py restore  <target> <config> <saved>    put saved servers back if missing

Targets: codexcli (TOML, ~/.codex/config.toml), claudecode (JSON, ~/.claude.json).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIST = ROOT / "config" / "mcp-app-managed.txt"
MCP_JSONC = ROOT / ".rulesync" / "mcp.jsonc"
TARGETS = ("claudecode", "codexcli")


def kept_names(target: str, list_path: Path = LIST) -> list[str]:
    if target not in TARGETS:
        sys.exit(f"mcp_keep: unknown target {target}")
    names: list[str] = []
    for n, raw in enumerate(list_path.read_text().splitlines(), 1) if list_path.exists() else []:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2 or parts[0] not in TARGETS or not re.fullmatch(r"[A-Za-z0-9_-]+", parts[1]):
            sys.exit(f"mcp_keep: {list_path}:{n}: expected '<claudecode|codexcli> <name>', got {raw!r}")
        if parts[0] == target:
            names.append(parts[1])
    return names


def check_no_overlap(names: list[str], mcp_jsonc: Path = MCP_JSONC) -> None:
    text = mcp_jsonc.read_text() if mcp_jsonc.exists() else ""
    for name in names:
        if re.search(rf'^\s*"{re.escape(name)}"\s*:', text, re.M):
            sys.exit(f"mcp_keep: {name} is both app-managed and defined in {mcp_jsonc}")


def _read(p: Path) -> str:
    """Bytes-faithful read: no newline translation (Windows would turn CRLF/LF around)."""
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()


def _write(p: Path, text: str) -> None:
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)


# --- TOML (codexcli): text-level, so the app's formatting survives untouched ---

def _header_server(line: str) -> str | None:
    """Server name if line is a [mcp_servers.<name>] or [mcp_servers.<name>.*] header."""
    m = re.match(r'\s*\[\s*mcp_servers\s*\.\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_-]+))\s*[.\]]', line)
    return next(g for g in m.groups() if g) if m else None


def _is_header(line: str) -> bool:
    return line.lstrip().startswith("[")


def toml_split(text: str, names: list[str]) -> tuple[str, str]:
    """(rest, kept): kept holds every table of the named servers, verbatim."""
    rest: list[str] = []
    kept: list[str] = []
    in_kept = False
    for line in text.splitlines(keepends=True):
        if _is_header(line):
            in_kept = _header_server(line) in names
        (kept if in_kept else rest).append(line)
    return "".join(rest), "".join(kept)


def toml_present(text: str) -> set[str]:
    return {s for line in text.splitlines() if _is_header(line) and (s := _header_server(line))}


def toml_restore(text: str, saved: str, names: list[str]) -> str:
    present = toml_present(text)
    missing = [n for n in names if n not in present]
    if not missing or not saved.strip():
        return text
    _, block = toml_split(saved, missing)
    if not block.strip():
        return text
    eol = "\r\n" if "\r\n" in text else "\n"
    block = block.replace("\r\n", "\n").rstrip("\n").replace("\n", eol) + eol
    if not text or text.endswith(eol + eol):
        sep = ""
    elif text.endswith(eol):
        sep = eol
    else:
        sep = eol + eol
    return text + sep + block


# --- JSON (claudecode) ---

def json_split(text: str, names: list[str]) -> tuple[dict, dict]:
    data = json.loads(text) if text.strip() else {}
    servers = data.get("mcpServers") or {}
    kept = {n: servers[n] for n in names if n in servers}
    rest = dict(data)
    if "mcpServers" in data:
        rest["mcpServers"] = {k: v for k, v in servers.items() if k not in names}
    return rest, kept


def json_restore(text: str, saved: dict) -> str:
    data = json.loads(text) if text.strip() else {}
    servers = data.get("mcpServers") or {}
    missing = {k: v for k, v in saved.items() if k not in servers}
    if not missing:
        return text
    return json.dumps({**data, "mcpServers": {**servers, **missing}}, indent=2) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "names":
        print("\n".join(kept_names(argv[1])))
        return 0
    if len(argv) != 4 or argv[0] not in ("extract", "strip", "restore"):
        sys.exit(__doc__)
    cmd, target, config, other = argv
    names = kept_names(target)
    check_no_overlap(names)
    cfg = Path(config)
    text = _read(cfg) if cfg.exists() else ""
    toml = target == "codexcli"
    if cmd == "extract":
        kept = toml_split(text, names)[1] if toml else json.dumps(json_split(text, names)[1])
        _write(Path(other), kept)
    elif cmd == "strip":
        rest = toml_split(text, names)[0] if toml else json.dumps(json_split(text, names)[0], indent=2) + "\n"
        Path(other).parent.mkdir(parents=True, exist_ok=True)
        _write(Path(other), rest)
    else:
        saved = _read(Path(other)) if Path(other).exists() else ""
        if toml:
            new = toml_restore(text, saved, names)
        else:
            new = json_restore(text, json.loads(saved) if saved.strip() else {})
        if new != text:
            _write(cfg, new)
            print(f"{target}: kept app-managed MCP server(s): {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
