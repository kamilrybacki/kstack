---
name: opencode
description: Interactive OpenCode CLI session on lw-main
command: export PATH="$HOME/.local/bin:$PATH"; [ -r "$HOME/.config/splicedock/token" ] && export SPLICEDOCK_MCP_TOKEN="$(tr -d '[:space:]' < "$HOME/.config/splicedock/token")"; exec "$HOME/.local/bin/opencode"
---
You are running inside Herdr (herdr-core / `hc`) on lw-main.
Run `hc --skill` if you need to delegate to or communicate with sibling agents.
