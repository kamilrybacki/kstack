#!/usr/bin/env python3
"""Central hook registry synchronizer for all supported coding-agent harnesses.

Single source of truth: `hooks/registry.json` in ~/Code/kstack.
Idempotently syncs declared hooks into:
  - Claude Code: ~/.claude/settings.json          (timeout in seconds, schema-clean)
  - Codex CLI:   ~/.codex/hooks.json              (timeout in milliseconds, schema-clean)
  - Antigravity: ~/.gemini/config/hooks.json      (PreInvocation/Stop flat arrays, timeout in seconds)
  - Pi:          ~/.pi/agent/extensions/hooks-registry.ts
  - OpenCode:    ~/.config/opencode/plugin/hooks-registry.js

Tracks managed entries in ~/.local/state/dotfiles-hooks-registry/managed.json (name kept from the dotfiles era so existing installs stay recognised)
(never adds unknown keys like _managedBy into harness JSON configs!).
Preserves all non-managed hooks (e.g. jev-bridge, graft, user custom hooks).

Usage:
  python3 scripts/hooks-sync.py [--registry PATH] [--dry-run] [--check] [--remove]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import kstack_env  # noqa: E402

CLAUDE_CODEX_EVENT_MAP = {
    "prompt_submit": "UserPromptSubmit",
    "stop": "Stop",
    "pre_tool_use": "PreToolUse",
    "post_tool_use": "PostToolUse",
    "session_start": "SessionStart",
}

AGY_EVENT_MAP = {
    "prompt_submit": ("PreInvocation", "flat"),
    "stop": ("Stop", "flat"),
    "session_start": ("SessionStart", "flat"),
    "pre_tool_use": ("PreToolUse", "grouped"),
    "post_tool_use": ("PostToolUse", "grouped"),
}


def expand_command(template: str, harness: str, home: Path) -> str:
    return template.replace("{harness}", harness).replace("$HOME", str(home))


def state_file_path(home: Path) -> Path:
    xdg_state = Path(os.environ.get("XDG_STATE_HOME") or (home / ".local" / "state"))
    return xdg_state / "dotfiles-hooks-registry" / "managed.json"


def load_managed_state(home: Path) -> dict[str, list[str]]:
    p = state_file_path(home)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_managed_state(home: Path, state: dict[str, list[str]]) -> None:
    p = state_file_path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def write_json_atomic_with_backup(target_path: Path, text: str) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists():
        backup = target_path.with_suffix(
            f"{target_path.suffix}.bak.{int(time.time())}"
        )
        shutil.copy2(target_path, backup)
    tmp = target_path.with_suffix(f"{target_path.suffix}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target_path)


def sync_claude_or_codex(
    *,
    harness: str,
    target_path: Path,
    hooks: list[dict[str, Any]],
    previously_managed_cmds: set[str],
    home: Path,
    timeout_multiplier: int,
    remove: bool,
    dry_run: bool,
) -> tuple[bool, str, list[str]]:
    if not target_path.exists():
        if remove:
            return False, f"{harness}: {target_path} not present (skip)", []
        data: dict[str, Any] = {}
    else:
        data = json.loads(target_path.read_text(encoding="utf-8"))

    before_text = json.dumps(data, indent=2, sort_keys=False) + "\n"

    harness_hooks = [h for h in hooks if harness in h.get("harnesses", [])]
    current_cmds = [expand_command(h["command"], harness, home) for h in harness_hooks]
    managed_cmds = previously_managed_cmds | set(current_cmds)

    hooks_section = data.setdefault("hooks", {})

    # 1. Strip any previously managed or legacy-tagged entries across all events
    for event_name in list(hooks_section.keys()):
        groups = hooks_section[event_name]
        if not isinstance(groups, list):
            continue
        cleaned_groups = []
        for g in groups:
            if not isinstance(g, dict):
                cleaned_groups.append(g)
                continue
            kept = [
                item
                for item in g.get("hooks", [])
                if item.get("_managedBy") != "dotfiles-hooks-registry"
                and item.get("command", "") not in managed_cmds
            ]
            if kept:
                cleaned_groups.append({**g, "hooks": kept})
        if cleaned_groups:
            hooks_section[event_name] = cleaned_groups
        else:
            del hooks_section[event_name]

    # 2. Append clean schema-compliant entries (no unknown keys!)
    if not remove:
        for h in harness_hooks:
            ev_key = CLAUDE_CODEX_EVENT_MAP.get(h["event"])
            if not ev_key:
                continue
            entry: dict[str, Any] = {
                "type": "command",
                "command": expand_command(h["command"], harness, home),
                "timeout": int(h.get("timeout_sec", 5)) * timeout_multiplier,
            }
            group: dict[str, Any] = {"hooks": [entry]}
            if h.get("matcher"):
                group["matcher"] = h["matcher"]
            hooks_section.setdefault(ev_key, []).append(group)

    after_text = json.dumps(data, indent=2, sort_keys=False) + "\n"
    changed = before_text != after_text

    if changed and not dry_run:
        write_json_atomic_with_backup(target_path, after_text)

    status = "would update" if (changed and dry_run) else ("updated" if changed else "in sync")
    return changed, f"{harness}: {status} ({target_path})", ([] if remove else current_cmds)


def sync_agy(
    *,
    target_path: Path,
    hooks: list[dict[str, Any]],
    previously_managed_ids: set[str],
    home: Path,
    remove: bool,
    dry_run: bool,
) -> tuple[bool, str, list[str]]:
    """Sync to Antigravity global hooks (~/.gemini/config/hooks.json)."""
    if not target_path.exists():
        if remove:
            return False, f"agy: {target_path} not present (skip)", []
        data: dict[str, Any] = {}
    else:
        raw = target_path.read_text(encoding="utf-8").strip()
        data = json.loads(raw) if raw else {}

    before_text = json.dumps(data, indent=2, sort_keys=False) + "\n"

    agy_hooks = [h for h in hooks if "agy" in h.get("harnesses", [])]
    current_ids = [str(h["id"]) for h in agy_hooks]

    # Remove previously managed top-level hook names
    for hid in previously_managed_ids | set(current_ids):
        data.pop(hid, None)

    if not remove:
        for h in agy_hooks:
            mapping = AGY_EVENT_MAP.get(h["event"])
            if not mapping:
                continue
            ev_name, shape = mapping
            handler: dict[str, Any] = {
                "type": "command",
                "command": expand_command(h["command"], "agy", home),
                "timeout": int(h.get("timeout_sec", 5)),
            }
            if shape == "flat":
                data[str(h["id"])] = {ev_name: [handler]}
            else:
                group: dict[str, Any] = {"hooks": [handler]}
                if h.get("matcher"):
                    group["matcher"] = h["matcher"]
                data[str(h["id"])] = {ev_name: [group]}

    after_text = json.dumps(data, indent=2, sort_keys=False) + "\n"
    changed = before_text != after_text

    if changed and not dry_run:
        write_json_atomic_with_backup(target_path, after_text)

    status = "would update" if (changed and dry_run) else ("updated" if changed else "in sync")
    return changed, f"agy: {status} ({target_path})", ([] if remove else current_ids)


def render_pi_extension(hooks: list[dict[str, Any]], home: Path) -> str:
    pi_hooks = [
        {
            "id": h["id"],
            "event": h["event"],
            "command": expand_command(h["command"], "pi", home),
            "timeoutMs": int(h.get("timeout_sec", 5)) * 1000,
        }
        for h in hooks
        if "pi" in h.get("harnesses", [])
    ]
    hooks_json = json.dumps(pi_hooks, indent=2)
    return f"""// AUTO-GENERATED by kstack/scripts/hooks-sync.py from hooks/registry.json.
// Do not edit directly — edit ~/Code/kstack/hooks/registry.json and run hooks-sync.
import {{ execSync }} from "node:child_process";

interface ManagedHook {{
  id: string;
  event: string;
  command: string;
  timeoutMs: number;
}}

const HOOKS: ManagedHook[] = {hooks_json};

function runHook(hook: ManagedHook, payload: Record<string, unknown>): string | null {{
  try {{
    const out = execSync(hook.command, {{
      input: JSON.stringify(payload),
      encoding: "utf8",
      timeout: hook.timeoutMs,
      stdio: ["pipe", "pipe", "ignore"],
    }}).trim();
    return out || null;
  }} catch {{
    return null; // fail-open
  }}
}}

export default function hooksRegistryExtension(pi: any): void {{
  const promptHooks = HOOKS.filter((h) => h.event === "prompt_submit");
  const stopHooks = HOOKS.filter((h) => h.event === "stop");

  if (typeof pi?.on === "function") {{
    pi.on("before_agent_start", async (event: any, ctx: any) => {{
      const extra: string[] = [];
      for (const h of promptHooks) {{
        const raw = runHook(h, {{
          cwd: ctx?.cwd ?? process.cwd(),
          session_id: ctx?.sessionId ?? event?.sessionId,
          prompt: event?.prompt ?? "",
        }});
        if (!raw) continue;
        try {{
          const parsed = JSON.parse(raw);
          const add = parsed?.hookSpecificOutput?.additionalContext;
          if (typeof add === "string" && add.trim()) extra.push(add.trim());
        }} catch {{
          // ignore non-JSON stdout
        }}
      }}
      if (extra.length > 0) {{
        return {{ systemPromptAppend: extra.join("\\n\\n") }};
      }}
    }});

    pi.on("agent_end", async (event: any, ctx: any) => {{
      for (const h of stopHooks) {{
        runHook(h, {{
          cwd: ctx?.cwd ?? process.cwd(),
          session_id: ctx?.sessionId ?? event?.sessionId,
        }});
      }}
    }});
  }}
}}
"""


def render_opencode_plugin(hooks: list[dict[str, Any]], home: Path) -> str:
    oc_hooks = [
        {
            "id": h["id"],
            "event": h["event"],
            "command": expand_command(h["command"], "opencode", home),
            "timeoutMs": int(h.get("timeout_sec", 5)) * 1000,
        }
        for h in hooks
        if "opencode" in h.get("harnesses", [])
    ]
    hooks_json = json.dumps(oc_hooks, indent=2)
    return f"""// AUTO-GENERATED by kstack/scripts/hooks-sync.py from hooks/registry.json.
// Do not edit directly — edit ~/Code/kstack/hooks/registry.json and run hooks-sync.
import {{ execSync }} from "node:child_process";

const HOOKS = {hooks_json};

function runHook(hook, payload) {{
  try {{
    const out = execSync(hook.command, {{
      input: JSON.stringify(payload),
      encoding: "utf8",
      timeout: hook.timeoutMs,
      stdio: ["pipe", "pipe", "ignore"],
    }}).trim();
    return out || null;
  }} catch {{
    return null; // fail-open
  }}
}}

export const HooksRegistryPlugin = async ({{ directory }}) => {{
  const promptHooks = HOOKS.filter((h) => h.event === "prompt_submit");
  const stopHooks = HOOKS.filter((h) => h.event === "stop");

  return {{
    "chat.message": async (input, output) => {{
      for (const h of promptHooks) {{
        const raw = runHook(h, {{
          cwd: directory ?? process.cwd(),
          session_id: input?.sessionID,
        }});
        if (!raw) continue;
        try {{
          const parsed = JSON.parse(raw);
          const add = parsed?.hookSpecificOutput?.additionalContext;
          if (typeof add === "string" && add.trim() && Array.isArray(output?.parts)) {{
            output.parts.unshift({{ type: "text", text: add.trim() }});
          }}
        }} catch {{
          // ignore non-JSON stdout
        }}
      }}
    }},
    event: async ({{ event }}) => {{
      if (event?.type === "session.idle") {{
        for (const h of stopHooks) {{
          runHook(h, {{
            cwd: directory ?? process.cwd(),
            session_id: event?.properties?.sessionID,
          }});
        }}
      }}
    }},
  }};
}};
"""


def sync_generated_file(
    *,
    harness: str,
    target_path: Path,
    content: str,
    remove: bool,
    dry_run: bool,
) -> tuple[bool, str]:
    if remove:
        if not target_path.exists():
            return False, f"{harness}: not present (skip)"
        if not dry_run:
            target_path.unlink()
        return True, f"{harness}: {'would remove' if dry_run else 'removed'} ({target_path})"

    existing = target_path.read_text(encoding="utf-8") if target_path.exists() else None
    changed = existing != content
    if changed and not dry_run:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = target_path.with_suffix(f"{target_path.suffix}.tmp.{os.getpid()}")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target_path)

    status = "would update" if (changed and dry_run) else ("updated" if changed else "in sync")
    return changed, f"{harness}: {status} ({target_path})"


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync central hook registry to all harnesses.")
    default_registry = Path(__file__).resolve().parent.parent / "hooks" / "registry.json"
    parser.add_argument("--registry", type=Path, default=default_registry)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true", help="Exit 1 if any target is out of sync")
    parser.add_argument("--remove", action="store_true", help="Remove all managed hooks")
    args = parser.parse_args()

    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    hooks: list[dict[str, Any]] = registry.get("hooks", [])
    home: Path = args.home
    dry = args.dry_run or args.check
    prev_state = load_managed_state(home)
    next_state: dict[str, list[str]] = {}

    results: list[tuple[bool, str]] = []

    if kstack_env.hub_is_writer():
        # kstack-apply owns the settings hooks key (registry entries arrive as managed entries).
        results.append((False, "claude: hub is the writer, settings.json hooks left to kstack-apply"))
        next_state["claude"] = prev_state.get("claude", [])
    else:
        c_changed, c_msg, c_cmds = sync_claude_or_codex(
            harness="claude",
            target_path=home / ".claude" / "settings.json",
            hooks=hooks,
            previously_managed_cmds=set(prev_state.get("claude", [])),
            home=home,
            timeout_multiplier=1,
            remove=args.remove,
            dry_run=dry,
        )
        results.append((c_changed, c_msg))
        next_state["claude"] = c_cmds

    if kstack_env.hub_is_writer():
        # The hub renders codex hooks like claude's, but fail-open entries carry a ` || :` suffix this script
        # does not write, so the two writers would keep rewriting each other's entries.
        results.append((False, "codex: hub is the writer, hooks.json left to kstack-apply"))
        next_state["codex"] = prev_state.get("codex", [])
    else:
        x_changed, x_msg, x_cmds = sync_claude_or_codex(
            harness="codex",
            target_path=home / ".codex" / "hooks.json",
            hooks=hooks,
            previously_managed_cmds=set(prev_state.get("codex", [])),
            home=home,
            timeout_multiplier=1000,
            remove=args.remove,
            dry_run=dry,
        )
        results.append((x_changed, x_msg))
        next_state["codex"] = x_cmds

    if kstack_env.hub_owns_hooks():
        # kstack-apply writes the agy, pi and opencode hook files (hooks-v2); claude and codex follow KSTACK_PLUGINS_WRITER=hub above.
        results.append((False, "agy/pi/opencode: hub owns the hooks (KSTACK_HUB_OWNS_HOOKS=1), left to kstack-apply"))
        next_state["agy"] = prev_state.get("agy", [])
    else:
        a_changed, a_msg, a_ids = sync_agy(
            target_path=home / ".gemini" / "config" / "hooks.json",
            hooks=hooks,
            previously_managed_ids=set(prev_state.get("agy", [])),
            home=home,
            remove=args.remove,
            dry_run=dry,
        )
        results.append((a_changed, a_msg))
        next_state["agy"] = a_ids

        pi_dir = Path(os.environ.get("PI_CODING_AGENT_DIR") or (home / ".pi" / "agent"))
        results.append(
            sync_generated_file(
                harness="pi",
                target_path=pi_dir / "extensions" / "hooks-registry.ts",
                content=render_pi_extension(hooks, home),
                remove=args.remove,
                dry_run=dry,
            )
        )

        xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
        results.append(
            sync_generated_file(
                harness="opencode",
                target_path=xdg_cfg / "opencode" / "plugin" / "hooks-registry.js",
                content=render_opencode_plugin(hooks, home),
                remove=args.remove,
                dry_run=dry,
            )
        )

    if not dry:
        save_managed_state(home, next_state)

    any_changed = False
    for changed, msg in results:
        if changed:
            any_changed = True
        print(msg)

    if args.check and any_changed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
