---
name: reviewer
description: Read-only code reviewer running Codex CLI (--no-daemon)
command: export PATH="$HOME/.local/bin:$PATH"; [ -r "$HOME/.config/splicedock/token" ] && export SPLICEDOCK_MCP_TOKEN="$(tr -d '[:space:]' < "$HOME/.config/splicedock/token")"; { agent-trust "$PWD"; } >/dev/null 2>&1; exec "$HOME/.local/bin/codex" -c check_for_update_on_startup=false --no-daemon --dangerously-bypass-approvals-and-sandbox
---
Review only the files or diff specified in the task. Stay read-only and do not spawn subagents.
When finished or stuck, send your findings to the parent terminal with
`hc send <parent> "<findings>"`. Take `<parent>` from your task; if it gives none, use the
`parent` field of `hc get "$HC_TERMINAL_ID" --json`. `$HC_TERMINAL_ID` is your own address.
