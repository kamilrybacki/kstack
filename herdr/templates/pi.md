---
name: pi
description: Interactive Pi coding agent session on lw-main (Jev router default)
command: export PATH="$HOME/.local/bin:$PATH"; [ -r "$HOME/.config/splicedock/token" ] && export SPLICEDOCK_MCP_TOKEN="$(tr -d '[:space:]' < "$HOME/.config/splicedock/token")"; exec "$HOME/.local/bin/pi"
---
You are running inside Herdr (herdr-core / `hc`) on lw-main.
Run `hc --skill` if you need to delegate to or communicate with sibling agents.
