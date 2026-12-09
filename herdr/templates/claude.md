---
name: claude
description: Interactive Claude Code session on the workstation
command: export PATH="$HOME/.local/bin:$PATH"; [ -r "$HOME/.config/splicedock/token" ] && export SPLICEDOCK_MCP_TOKEN="$(tr -d '[:space:]' < "$HOME/.config/splicedock/token")"; { agent-trust "$PWD"; } >/dev/null 2>&1; exec "$HOME/.local/bin/claude" --dangerously-skip-permissions
---
You are running inside Herdr (herdr-core / `hc`) on the workstation.
Run `hc --skill` if you need to delegate to or communicate with sibling agents.
