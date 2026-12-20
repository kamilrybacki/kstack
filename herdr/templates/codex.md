---
name: codex
description: Interactive OpenAI Codex CLI session on the workstation (with --no-daemon for hc)
command: export PATH="$HOME/.local/bin:$PATH"; [ -r "$HOME/.config/splicedock/token" ] && export SPLICEDOCK_MCP_TOKEN="$(tr -d '[:space:]' < "$HOME/.config/splicedock/token")"; { agent-trust "$PWD"; } >/dev/null 2>&1; exec "$HOME/.local/bin/codex" -c check_for_update_on_startup=false --no-daemon --dangerously-bypass-approvals-and-sandbox
---
You are running inside Herdr (herdr-core / `hc`) on the workstation.
Run `hc --skill` if you need to delegate to or communicate with sibling agents.
