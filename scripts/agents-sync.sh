#!/usr/bin/env bash
# Regenerate every agent's instruction file from the single source of truth
# (.rulesync/rules/*.md) using rulesync. Edit the shared blocks ONCE there and
# run this; every agent gets its native file. See .rulesync/AGENTS-SYNC.md.
#
# delete:false in rulesync.jsonc guarantees ~/.claude/rules/ (the vendored ECC
# rules tree, copied by scripts/claude-home.py) is never pruned.
set -euo pipefail
cd "$(dirname "$0")/.."   # kstack root (holds .rulesync/ + rulesync.jsonc)

. scripts/lib/host-tools.sh
RS=./node_modules/.bin/rulesync
[ -x "$RS" ] || { echo "rulesync not installed — run: npm install" >&2; exit 1; }

. scripts/lib/stage-mcp.sh

# Helpers on PATH first: splicedock-headers is the MCP headersHelper below.
bash splicedock/install.sh

# Local agents → their live global paths.
# KSTACK_HUB_OWNS_INSTRUCTIONS=1: kstack-hub broadcasts CLAUDE.md / AGENTS.md
# (hub/bundle.json), so the three `--features rules` steps below are skipped.
# KSTACK_HUB_OWNS_MCP=1: the hub receiver (managed.mcp) writes the MCP server
# config of all four harnesses, so every mcp_generate below and the legacy
# `mcp remove` cleanup are skipped.
# KSTACK_HUB_OWNS_HOOKS=1: the hub pushes the agy/pi/opencode hook files, so
# hooks-sync.py below leaves exactly those three alone (claude/codex unaffected).
# rules: claudecode supports global; codexcli does not, so it needs -o ~/.codex.
# mcp:   both support global (-g); rulesync REPLACES the MCP server set but keeps
#        all other settings (model/auth in config.toml, projects/history in
#        ~/.claude.json). Rendered per host from a staged copy (lib/stage-mcp.sh);
#        no secret is ever written — the token stays in ~/.config/splicedock/token.
hub_owns_instructions || "$RS" generate -g --targets claudecode --features rules
hub_owns_mcp || mcp_generate claudecode
hub_owns_instructions || "$RS" generate --targets codexcli --features rules -o "$(native_path "$HOME/.codex")"
hub_owns_mcp || mcp_generate codexcli
# OpenCode and Antigravity CLI (agy): MCP only (their rules come from elsewhere).
# rulesync writes the `mcp` key of ~/.config/opencode/opencode.jsonc (other keys
# are kept) and mcpServers of ~/.gemini/config/mcp_config.json. OpenCode reads
# the token through {file:...}; agy has no header support and goes through the
# splicedock-stdio bridge. KSTACK_SPLICEDOCK_PROFILE_AGY narrows agy's profile.
if command -v opencode >/dev/null || [ -d "${XDG_CONFIG_HOME:-$HOME/.config}/opencode" ]; then
  hub_owns_mcp || mcp_generate opencode
fi
if command -v agy >/dev/null || [ -d "$HOME/.gemini" ]; then
  mkdir -p "$HOME/.gemini/config"
  hub_owns_mcp || mcp_generate antigravity-cli
fi
# rulesync replaces the MCP server set, so retired names (cellarette,
# cellarette-operator, splicedock-operator) are already gone after mcp_generate; this stays as a
# belt-and-braces cleanup and is a no-op when they are absent.
if ! hub_owns_mcp; then
  if command -v claude >/dev/null; then
    for s in cellarette cellarette-operator splicedock-operator; do
      claude mcp remove -s user "$s" >/dev/null 2>&1 && echo "claude: removed legacy MCP server $s"
    done
  fi
  if command -v codex >/dev/null; then
    codex mcp remove cellarette >/dev/null 2>&1 && echo "codex: removed legacy MCP server cellarette"
  fi
fi
# Pi: rules only (rulesync's pi target has no MCP; Pi has no MCP client) plus our
# extensions. models.json/auth.json hold the LiteLLM key and stay host-local.
PI_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
if command -v pi >/dev/null || [ -d "$PI_DIR" ]; then
  mkdir -p "$PI_DIR/extensions"
  hub_owns_instructions || "$RS" generate --targets pi --features rules -o "$(native_path "$PI_DIR")"
  for f in pi/extensions/*.ts; do
    [ -f "$f" ] && cp -f "$f" "$PI_DIR/extensions/$(basename "$f")"
  done
  if hub_owns_instructions; then pi_what="extension(s)"; else pi_what="rules + extension(s)"; fi
  echo "pi: $(ls pi/extensions/*.ts | wc -l) $pi_what synced to $PI_DIR"
fi

# Claude Code home: settings.json merge (plugins unless the hub writes them, env, hooks), hooks, RTK.md,
# rules/ tree. Additive; never touches permissions or secrets.
python3 scripts/claude-home.py sync

# OpenCode agents. One markdown file per
# agent, copied byte-faithfully. Additive: only same-named files are overwritten; the
# user's other agents and opencode.json are never touched.
OC_AGENT_DST="${OPENCODE_AGENT_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode/agent}"
mkdir -p "$OC_AGENT_DST"
for f in opencode/agent/*.md; do
  [ -f "$f" ] || continue
  cp -f "$f" "$OC_AGENT_DST/$(basename "$f")"
done
echo "opencode agents: synced $(ls opencode/agent/*.md | wc -l) to $OC_AGENT_DST"

# optimAIzr (token-spend analysis, rule 60-optimaizr.md): pinned CLI in ~/.local (the npm
# global prefix /usr/local is root-owned) plus its Claude Code plugin (per-turn cost line,
# retry-loop guard). The pin comes from plugins/manifest.json. When the hub is the plugin
# writer (KSTACK_PLUGINS_WRITER=hub) kstack-apply installs and updates both, so this only
# reports. The statusline is NOT touched (ccstatusline stays).
OPTIMAIZR_VERSION="$(python3 scripts/claude-home.py npm-pin optimaizr)"
if [ "$(python3 scripts/claude-home.py plugins-writer)" = "hub" ]; then
  echo "optimaizr: $(optimaizr --version 2>/dev/null | head -1) (plugins are hub-managed; pin $OPTIMAIZR_VERSION)"
else
  if [ "$(optimaizr --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)" != "$OPTIMAIZR_VERSION" ]; then
    npm install -g --prefix "$HOME/.local" --no-fund --no-audit "optimaizr@$OPTIMAIZR_VERSION" >/dev/null
  fi
  echo "optimaizr: $(optimaizr --version 2>/dev/null | head -1)"
  if command -v claude >/dev/null; then
    claude plugin marketplace list 2>/dev/null | grep -q optimaizr \
      || claude plugin marketplace add blendbunjaku/optimaizr >/dev/null
    claude plugin list 2>/dev/null | grep -q 'optimaizr@optimaizr' \
      || claude plugin install optimaizr@optimaizr >/dev/null
    echo "optimaizr: Claude Code plugin present"
  fi
fi

# Central hook registry (hooks/registry.json) → Claude Code, Codex, Pi, OpenCode.
# With KSTACK_PLUGINS_WRITER=hub it skips the Claude settings.json (kstack-apply owns it).
# Idempotent; preserves non-managed hooks (jev-bridge, graft, user custom hooks).
python3 scripts/hooks-sync.py

echo "agents synced."
