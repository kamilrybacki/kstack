#!/usr/bin/env bash
# Drift guard: fail (non-zero) if any agent's live file is out of sync with the
# .rulesync/ source. Use in a pre-commit hook or CI. Read-only — never writes.
set -euo pipefail
cd "$(dirname "$0")/.."

. scripts/lib/host-tools.sh
RS=./node_modules/.bin/rulesync
[ -x "$RS" ] || { echo "rulesync not installed — run: npm install" >&2; exit 1; }

rc=0
. scripts/lib/stage-mcp.sh

hub_owns_instructions || "$RS" generate -g --targets claudecode --features rules --check || rc=1
hub_owns_mcp || mcp_generate claudecode --check || rc=1
hub_owns_instructions || "$RS" generate --targets codexcli --features rules -o "$(native_path "$HOME/.codex")" --check || rc=1
hub_owns_mcp || mcp_generate codexcli --check || rc=1
if command -v opencode >/dev/null || [ -d "${XDG_CONFIG_HOME:-$HOME/.config}/opencode" ]; then
  hub_owns_mcp || mcp_generate opencode --check || rc=1
fi
if command -v agy >/dev/null || [ -d "$HOME/.gemini" ]; then
  hub_owns_mcp || mcp_generate antigravity-cli --check || rc=1
fi
python3 scripts/claude-home.py check || rc=1
PI_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
if [ -d "$PI_DIR" ]; then
  hub_owns_instructions || "$RS" generate --targets pi --features rules -o "$(native_path "$PI_DIR")" --check || rc=1
  for f in pi/extensions/*.ts; do
    cmp -s "$f" "$PI_DIR/extensions/$(basename "$f")" || { echo "DRIFT  pi extension: $(basename "$f")"; rc=1; }
  done
fi

[ "$rc" -eq 0 ] && echo "all agents in sync." || echo "drift detected — run: npm run agents:sync" >&2
exit "$rc"
