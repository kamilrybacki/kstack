#!/usr/bin/env python3
"""Install the Claude Code home pieces that rulesync does not model.

  claude-home.py sync     merge claude-home/settings.json into ~/.claude/settings.json,
                          copy hooks, RTK.md and the rules/ tree
  claude-home.py check    read-only drift report (exit 1 on drift)
  claude-home.py url      print the splicedock MCP URL this host uses
  claude-home.py plugins-writer
                          print `hub` when KSTACK_PLUGINS_WRITER=hub (the hub owns the
                          plugin set via kstack-apply), else `local`
  claude-home.py npm-pin <name>
                          print the exact version pinned in plugins/manifest.json
  claude-home.py render-mcp <mcp.jsonc> <claudecode|codexcli|opencode|antigravity-cli>
                          fill ${KSTACK_SPLICEDOCK_URL} in a STAGED copy of
                          .rulesync/mcp.jsonc and pin the splicedock line for
                          this host and agent

Site values (splicedock URL, per-host SPLICEDOCK_MCP_URL override) come from the
environment or ~/.config/kstack/env, never from this repo (config/kstack.env.example).

The settings merge is additive and idempotent. It never touches permissions,
sandbox, autoMode, skipDangerousModePermissionPrompt or any env key it does not
own (e.g. a SPLICEDOCK_MCP_TOKEN already there). Preferences (model, effort,
statusLine, ...) are only set when absent, so /model choices survive a sync.
"""
import copy
import filecmp
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import kstack_env  # noqa: E402

PLACEHOLDER = "${KSTACK_SPLICEDOCK_URL}"
SRC = ROOT / "claude-home"
HOME = Path.home()
CLAUDE = HOME / ".claude"
SETTINGS = CLAUDE / "settings.json"

RTK_HOOK = "rtk-rewrite.sh"
RTK_HASH = CLAUDE / "hooks" / ".rtk-hook.sha256"
HOOK_FILES = [RTK_HOOK, "ov-mirror-reminder.sh"]


def load_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def plugins_writer() -> str:
    """`hub` when kstack-apply owns plugins, the settings plugin keys and the settings hooks on this host."""
    return "hub" if kstack_env.hub_is_writer() else "local"


def npm_pin(name: str) -> str:
    """The exact npm version the plugin manifest pins for `name`."""
    manifest = load_json(ROOT / "plugins" / "manifest.json")
    entry = manifest.get("npm", {}).get(name)
    if not isinstance(entry, dict) or not entry.get("version"):
        sys.exit(f"claude-home: {name} is not pinned in plugins/manifest.json")
    return entry["version"]


def expand(cmd: str) -> str:
    return os.path.expanduser(cmd.replace("$HOME", str(HOME)))


def merge_hooks(current: dict, wanted: dict) -> dict:
    """Append each wanted hook group unless its command is already registered
    for that event (compared after $HOME/~ expansion)."""
    hooks = copy.deepcopy(current)
    for event, groups in wanted.items():
        if event.startswith("$"):
            continue
        have = {expand(h.get("command", "")) for g in hooks.get(event, []) for h in g.get("hooks", [])}
        for group in groups:
            new = copy.deepcopy(group)
            for h in new["hooks"]:
                h["command"] = expand(h["command"])
            if all(h["command"] in have for h in new["hooks"]):
                continue
            hooks.setdefault(event, []).append(new)
            have.update(h["command"] for h in new["hooks"])
    return hooks


def merged_settings(current: dict) -> dict:
    base = load_json(SRC / "settings.json")
    out = copy.deepcopy(current)
    for key, value in base["preferences"].items():
        out.setdefault(key, copy.deepcopy(value))
    if plugins_writer() == "local":  # with the hub as writer these keys are replaced, not merged
        for key in ("enabledPlugins", "extraKnownMarketplaces"):
            out[key] = {**out.get(key, {}), **base[key]}
    out["env"] = {**out.get("env", {}), **base["env"]}
    if plugins_writer() == "hub":  # the hub replaces the whole hooks key (authoritative hooks)
        return out
    wanted = dict(base["hooks"])
    out["hooks"] = merge_hooks(out.get("hooks", {}), wanted)
    return out


def file_pairs() -> list[tuple[Path, Path]]:
    """(source, destination) for every file this script installs."""
    pairs = [(SRC / "hooks" / f, CLAUDE / "hooks" / f) for f in HOOK_FILES]
    pairs.append((SRC / "RTK.md", CLAUDE / "RTK.md"))
    # Vendored snapshot of the everything-claude-code rules (common + languages),
    # so a new host does not depend on whichever plugin version it pulls.
    rules = SRC / "rules"
    pairs += [(f, CLAUDE / "rules" / f.relative_to(rules)) for f in sorted(rules.rglob("*.md"))]
    return pairs


def rtk_hook_hash_line() -> str:
    """The line rtk keeps in .rtk-hook.sha256 for the installed hook."""
    digest = hashlib.sha256((CLAUDE / "hooks" / RTK_HOOK).read_bytes()).hexdigest()
    return f"{digest}  {RTK_HOOK}\n"


def trust_rtk_hook() -> None:
    """Re-pin rtk's integrity hash to our hook.

    rtk refuses to run ("hook integrity check FAILED") when the hook differs from
    the hash it stored at `rtk init`; our hook is a modified copy, so pin it here.
    """
    if not (CLAUDE / "hooks" / RTK_HOOK).exists():
        return
    line = rtk_hook_hash_line()
    if RTK_HASH.exists():
        if RTK_HASH.read_text() == line:
            return
        RTK_HASH.chmod(0o644)
    RTK_HASH.write_text(line)
    RTK_HASH.chmod(0o444)
    print(f"claude-home: pinned rtk hook hash in {RTK_HASH}")


def sync() -> int:
    copied = 0
    for src, dst in file_pairs():
        if dst.exists() and filecmp.cmp(src, dst, shallow=False):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    print(f"claude-home: {copied} file(s) updated under {CLAUDE}")
    trust_rtk_hook()

    current = load_json(SETTINGS)
    new = merged_settings(current)
    if new == current:
        print("claude-home: settings.json unchanged")
        return 0
    CLAUDE.mkdir(parents=True, exist_ok=True)
    if SETTINGS.exists():
        shutil.copy2(SETTINGS, SETTINGS.with_name("settings.json.pre-sync"))
    tmp = SETTINGS.with_name("settings.json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(new, indent=2) + "\n")
    os.replace(tmp, SETTINGS)
    changed = sorted(k for k in new if new.get(k) != current.get(k))
    print(f"claude-home: settings.json merged ({', '.join(changed)}); backup settings.json.pre-sync")
    return 0


def check() -> int:
    rc = 0
    for src, dst in file_pairs():
        if not (dst.exists() and filecmp.cmp(src, dst, shallow=False)):
            print(f"DRIFT  claude-home: {dst}")
            rc = 1
    if (CLAUDE / "hooks" / RTK_HOOK).exists() and not (
        RTK_HASH.exists() and RTK_HASH.read_text() == rtk_hook_hash_line()
    ):
        print(f"DRIFT  claude-home: {RTK_HASH}")
        rc = 1
    current = load_json(SETTINGS)
    new = merged_settings(current)
    for key in sorted(k for k in new if new.get(k) != current.get(k)):
        print(f"DRIFT  claude-home: settings.json .{key}")
        rc = 1
    if rc == 0:
        print("ok     claude-home")
    return rc


def splicedock_base() -> str:
    """KSTACK_SPLICEDOCK_URL: the edge MCP URL without a query string."""
    return kstack_env.get("KSTACK_SPLICEDOCK_URL").rstrip("?")


def splicedock_url() -> str:
    """SPLICEDOCK_MCP_URL (env or kstack env file) pins this host, e.g. a local
    aggregator; otherwise the edge with profile `workspace`."""
    return kstack_env.get("SPLICEDOCK_MCP_URL", required=False) or f"{splicedock_base()}?profile=workspace"


TARGETS = ("claudecode", "codexcli", "opencode", "antigravity-cli")
PROFILE_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
OPENCODE_TOKEN = "{file:~/.config/splicedock/token}"


def agy_url() -> str:
    """Antigravity (Gemini) may get a narrower splicedock profile than the
    first-party agents: KSTACK_SPLICEDOCK_PROFILE_AGY, default `workspace`.
    The token picks the profile on the edge, so splicedock-stdio needs
    ~/.config/splicedock/token-<profile> for anything but workspace."""
    profile = kstack_env.get("KSTACK_SPLICEDOCK_PROFILE_AGY", required=False) or "workspace"
    if not PROFILE_RE.match(profile):
        sys.exit(f"render-mcp: bad KSTACK_SPLICEDOCK_PROFILE_AGY {profile!r}")
    if profile == "workspace":
        return splicedock_url()
    return f"{splicedock_base()}?profile={profile}"


def splicedock_entry(target: str) -> dict:
    """The splicedock server as each agent can reach it:
    - claudecode: http + the splicedock-headers headersHelper.
    - codexcli: http + bearer_token_env_var (https only), required, timeout.
    - opencode: http + headers with opencode's {file:...} substitution, so the
      token is read at connect time and never written to its config.
    - antigravity-cli: agy cannot send HTTP headers, so a stdio bridge
      (splicedock-stdio -> mcp-remote) carries the token in its env."""
    if target == "antigravity-cli":
        return {"type": "stdio", "command": str(HOME / ".local" / "bin" / "splicedock-stdio"), "args": [agy_url()]}
    url = splicedock_url()
    entry = {"type": "http", "url": url}
    if target == "claudecode":
        entry["headersHelper"] = "splicedock-headers"
    elif target == "codexcli":
        entry["required"] = True
        entry["startup_timeout_sec"] = 30
        if url.startswith("https://"):
            entry["bearer_token_env_var"] = "SPLICEDOCK_MCP_TOKEN"
    elif url.startswith("https://"):
        entry["headers"] = {"Authorization": f"Bearer {OPENCODE_TOKEN}"}
    return entry


def render_mcp(path: str, target: str) -> int:
    """Pin the splicedock server to this host's URL (per agent, see
    splicedock_entry) and render the host-local herdr server."""
    if target not in TARGETS:
        sys.exit(f"render-mcp: unknown target {target}")
    entry = splicedock_entry(target)
    src = Path(path)
    lines = src.read_text().replace(PLACEHOLDER, splicedock_base()).splitlines(keepends=True)
    lines = _set_server_line(lines, "splicedock", entry, path)
    herdr = herdr_entry()
    lines = _set_server_line(lines, "herdr", herdr, path)
    src.write_text("".join(lines))
    print(f"splicedock ({target}): {entry.get('url') or entry['args'][0]}")
    print(f"herdr ({target}): {herdr['args'][0] if herdr else 'not configured on this host, omitted'}")
    return 0


def herdr_entry() -> dict | None:
    """The herdr MCP server lives in a per-host checkout, so its path comes from
    KSTACK_HERDR_MCP_JS; a host without it gets no herdr server. HERDR_MCP_HC
    (KSTACK_HERDR_HC) and HERDR_MCP_APP (KSTACK_HERDR_APP) pin the hc and
    herdr-app binaries when the MCP process PATH may not include them."""
    js = kstack_env.get("KSTACK_HERDR_MCP_JS", required=False)
    if not js:
        return None
    entry: dict = {"type": "stdio", "command": kstack_env.get("KSTACK_NODE", required=False) or "node", "args": [expand(js)]}
    env = {}
    hc = kstack_env.get("KSTACK_HERDR_HC", required=False)
    if hc:
        env["HERDR_MCP_HC"] = expand(hc)
    app = kstack_env.get("KSTACK_HERDR_APP", required=False)
    if app:
        env["HERDR_MCP_APP"] = expand(app)
    if env:
        entry["env"] = env
    return entry


def _set_server_line(lines: list[str], name: str, entry: dict | None, path: str) -> list[str]:
    """Replace the one-line `"<name>": ...` server entry, or drop it when entry
    is None (the line must then end with a comma, so the JSON stays valid)."""
    hits = [i for i, line in enumerate(lines) if line.lstrip().startswith(f'"{name}":')]
    if len(hits) != 1:
        sys.exit(f"render-mcp: expected exactly one {name} line in {path}, found {len(hits)}")
    i = hits[0]
    comma = "," if lines[i].rstrip().endswith(",") else ""
    if entry is None:
        if not comma:
            sys.exit(f"render-mcp: the {name} line in {path} must not be the last server")
        return lines[:i] + lines[i + 1 :]
    indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
    return lines[:i] + [f'{indent}"{name}": {json.dumps(entry)}{comma}\n'] + lines[i + 1 :]


if __name__ == "__main__":
    if sys.argv[1:2] == ["render-mcp"] and len(sys.argv) == 4:
        sys.exit(render_mcp(sys.argv[2], sys.argv[3]))
    if sys.argv[1:2] == ["npm-pin"] and len(sys.argv) == 3:
        print(npm_pin(sys.argv[2]))
        sys.exit(0)
    commands = {"plugins-writer": lambda: print(plugins_writer()) or 0, "sync": sync, "check": check, "url": lambda: print(splicedock_url()) or 0}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(f"usage: {sys.argv[0]} {{sync|check|url|plugins-writer|npm-pin <name>|render-mcp <mcp.jsonc> <target>}}")
    sys.exit(commands[sys.argv[1]]())
