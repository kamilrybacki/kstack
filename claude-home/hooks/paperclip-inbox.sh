#!/usr/bin/env bash
# SessionStart: Paperclip items waiting for the operator -> additionalContext (silent on failure).
# The MCP URL is a site value: KSTACK_PAPERCLIP_MCP_URL from the environment or from
# ${XDG_CONFIG_HOME:-~/.config}/kstack/env. The operator token lives in ~/.config/paperclip/operator-token.
# Set PAPERCLIP_HOOK_DEBUG=1 to see why it printed nothing.
exec python3 - <<'PY'
import json
import os
import re
import shlex
import sys
import urllib.request

SETTING = "KSTACK_PAPERCLIP_MCP_URL"


def mcp_url():
    if os.environ.get(SETTING):
        return os.environ[SETTING]
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    try:
        lines = open(os.path.join(cfg, "kstack", "env"), encoding="utf-8").read().splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == SETTING:
            words = shlex.split(value, comments=True)
            return words[0] if words else None
    return None


def call(url, auth, status):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "paperclip__paperclipListIssues", "arguments": {"status": status}}}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": auth, "content-type": "application/json", "accept": "application/json, text/event-stream",
        "user-agent": "claude-code-paperclip-hook/1.0"})
    text = urllib.request.urlopen(req, timeout=6).read().decode()
    m = re.search(r"data: (.*)", text)
    payload = json.loads(m.group(1) if m else text)
    inner = json.loads(payload["result"]["content"][0]["text"])
    return inner if isinstance(inner, list) else inner.get("issues", [])


def main():
    url = mcp_url()
    if not url:
        raise RuntimeError(f"{SETTING} is not set")
    # Token of the cellarette `operator` profile. Kept outside ~/.claude.json: a running
    # Claude Code session rewrites that file from memory and drops hand-added entries.
    with open(os.path.expanduser("~/.config/paperclip/operator-token"), encoding="utf-8") as fh:
        auth = f"Bearer {fh.read().strip()}"
    rows = []
    for status in ("in_review", "blocked", "todo"):
        rows += call(url, auth, status)
    items, seen = [], set()
    for i in rows:
        waiting = i.get("status") in ("in_review", "blocked") or (i.get("status") == "todo" and not i.get("assigneeAgentId"))
        if not waiting or i["identifier"] in seen:
            continue
        seen.add(i["identifier"])
        items.append(f"- {i['identifier']} [{i['status']}] {i.get('title', '')[:70]}")
    if not items:
        return
    ctx = (f"Paperclip (agent company) items waiting for the operator: {len(items)}. "
           "Mention this briefly at the start of the session; /paperclip acts on them.\n" + "\n".join(items[:12]))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}}))


try:
    main()
except Exception as exc:  # never break session start
    if os.environ.get("PAPERCLIP_HOOK_DEBUG"):
        print(f"paperclip-inbox: {exc}", file=sys.stderr)
PY
