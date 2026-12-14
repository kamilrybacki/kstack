# Sourced first by agents-sync.sh / agents-check.sh. Puts host-chosen tools on PATH
# from the process env or the kstack env file (${XDG_CONFIG_HOME:-~/.config}/kstack/env):
#   KSTACK_NODE_DIR  absolute dir holding node (beats PATH shims sshd/Git Bash can't run)
#   KSTACK_PYTHON    python interpreter to use as python3 (e.g. on Windows, where
#                    python3 on PATH is the WindowsApps stub)
# Read in bash: python itself may not be usable yet.
kstack_conf_get() {
  local key="$1" val="${!1:-}" file="${XDG_CONFIG_HOME:-$HOME/.config}/kstack/env"
  if [ -z "$val" ] && [ -f "$file" ]; then
    val="$(sed -n "s/^[[:space:]]*$key=//p" "$file" | tail -n1 | tr -d '\r')"
    val="${val%\"}"; val="${val#\"}"; val="${val%\'}"; val="${val#\'}"
  fi
  printf '%s' "$val"
}

# True when kstack-hub broadcasts the agent instruction files (CLAUDE.md,
# codex/pi AGENTS.md) to this host: set KSTACK_HUB_OWNS_INSTRUCTIONS=1 (env or
# the kstack env file) and agents:sync / agents:check stop rendering them
# locally, so the hub receiver is the only writer. Unset = local fallback.
hub_owns_instructions() {
  [ "$(kstack_conf_get KSTACK_HUB_OWNS_INSTRUCTIONS)" = 1 ]
}

# True when kstack-hub broadcasts the MCP server config (managed.mcp) to this
# host: set KSTACK_HUB_OWNS_MCP=1 (env or the kstack env file) and agents:sync /
# agents:check skip rulesync's MCP render and the legacy `mcp remove` cleanup,
# so the hub receiver is the only writer. Unset = local fallback. Independent
# of KSTACK_HUB_OWNS_INSTRUCTIONS.
hub_owns_mcp() {
  [ "$(kstack_conf_get KSTACK_HUB_OWNS_MCP)" = 1 ]
}

# True when kstack-hub pushes the agy, pi and opencode hook files (hooks-v2), so
# scripts/hooks-sync.py (run by agents-sync.sh) leaves exactly those three alone.
# claude and codex hooks are not covered: claude follows KSTACK_PLUGINS_WRITER=hub,
# codex stays a local write. Independent of the other KSTACK_HUB_OWNS_* flags.
hub_owns_hooks() {
  [ "$(kstack_conf_get KSTACK_HUB_OWNS_HOOKS)" = 1 ]
}

# True when kstack-hub ships splicedock-headers, splicedock-token-sync and
# codex-splicedock into ~/.local/bin (hub/bundle.json). splicedock/install.sh then
# stops symlinking those three (the receiver refuses a symlinked target and fails
# the whole apply); splicedock-stdio is still linked. Set KSTACK_HUB_OWNS_HELPERS=1
# in the env or the kstack env file. Independent of the other KSTACK_HUB_OWNS_* flags.
hub_owns_helpers() {
  [ "$(kstack_conf_get KSTACK_HUB_OWNS_HELPERS)" = 1 ]
}

kstack_host_tools() {
  local node py shim
  node="$(kstack_conf_get KSTACK_NODE_DIR)"
  if [ -n "$node" ]; then
    command -v cygpath >/dev/null 2>&1 && node="$(cygpath -u "$node")"
    PATH="$node:$PATH"
  fi
  py="$(kstack_conf_get KSTACK_PYTHON)"
  if [ -n "$py" ]; then
    command -v cygpath >/dev/null 2>&1 && py="$(cygpath -u "$py")"
    shim="$(mktemp -d)"
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$py" > "$shim/python3"
    chmod +x "$shim/python3"
    PATH="$shim:$PATH"
  fi
  export PATH
}
kstack_host_tools
