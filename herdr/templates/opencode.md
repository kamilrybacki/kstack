---
name: opencode
description: Interactive OpenCode CLI session on the workstation
command: export PATH="$HOME/.local/bin:$PATH"; [ -r "$HOME/.config/splicedock/token" ] && export SPLICEDOCK_MCP_TOKEN="$(tr -d '[:space:]' < "$HOME/.config/splicedock/token")"; exec "$HOME/.local/bin/opencode"
---
You are running inside Herdr (herdr-core / `hc`) on the workstation.
Run `hc --skill` if you need to delegate to or communicate with sibling agents.
