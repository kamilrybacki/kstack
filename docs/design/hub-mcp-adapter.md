# kstack-hub Phase 2b-2: MCP config broadcast

Status: design, implemented in the same PR. Builds on 2b-1 (instruction files).

## Problem

`npm run agents:sync` renders the MCP server set from `.rulesync/mcp.jsonc` into four
native configs on each host:

| Harness  | File                                   | Owned key            | Format |
|----------|----------------------------------------|----------------------|--------|
| claude   | `~/.claude.json`                       | `mcpServers`         | JSON   |
| codex    | `~/.codex/config.toml`                 | `[mcp_servers.*]`    | TOML   |
| opencode | `$XDG_CONFIG_HOME/opencode/opencode.jsonc` | `mcp`            | JSONC  |
| agy      | `~/.gemini/config/mcp_config.json`     | `mcpServers`         | JSON   |

Three things stop the hub from sending these as plain `file` mappings:

1. The entries are host-specific (splicedock URL and per-host override, herdr checkout
   path, node path). The hub cannot know them; they live in `~/.config/kstack/env`.
2. The files hold other state (projects/history in `.claude.json`, model/auth in
   `config.toml`, the user's own OpenCode settings). Only the server set is ours.
3. `.claude.json` and the OpenCode config dir are protected targets in the receiver.

## Decision

A new receiver section, `managed.mcp`, carries **host-neutral server specs with
placeholders**. The receiver resolves the placeholders from its own kstack env and
merges **only the servers it owns** into each native config, losslessly. Protected
paths stay protected for `file`/`exclusive` mappings; the MCP writer is a separate,
narrow code path that may touch only the owned key of these four files.

### Bundle format

```json
"mcp": {
  "claude":   [{"name": "splicedock", "spec": {...}, "requires": [...], "optional": [...], "https_only": [...]}],
  "codex":    [...],
  "opencode": [...],
  "agy":      [...]
}
```

- `name`: `^[A-Za-z0-9_-]{1,64}$`, unique per harness.
- `spec`: the server object in that harness's native shape (JSON). Values are strings,
  bools, ints, lists of strings or objects of strings. No floats, no null.
- Placeholders `${VAR}` may appear only inside string values, never in keys. `VAR` must
  be on a fixed receiver allowlist (below). Anything else rejects the plan.
- `requires`: vars that must resolve; if one is unset the whole server is omitted on
  this host (that is how herdr is skipped on a host without a herdr checkout).
- `optional`: dotted key paths in `spec` (e.g. `env.HERDR_MCP_HC`) dropped when a var
  they reference is unset. An unset var anywhere else rejects the plan.
- `https_only`: top-level keys dropped when the resolved `spec.url` is not `https://`
  (codex `bearer_token_env_var`, opencode `headers`), matching today's render-mcp.

### Placeholder allowlist (resolved on the receiver)

| Var | Value |
|-----|-------|
| `KSTACK_SPLICEDOCK_MCP_URL` | `SPLICEDOCK_MCP_URL` if set, else `${KSTACK_SPLICEDOCK_URL without trailing ?}?profile=workspace` |
| `KSTACK_SPLICEDOCK_AGY_URL` | same rule as `claude-home.py agy_url()` (`KSTACK_SPLICEDOCK_PROFILE_AGY`, validated `^[a-zA-Z0-9_-]{1,64}$`) |
| `KSTACK_HERDR_MCP_JS`, `KSTACK_HERDR_HC`, `KSTACK_HERDR_APP` | path, `~`/`$HOME` expanded |
| `KSTACK_NODE` | path, defaults to `node` |
| `HOME` | the receiver's injected HOME |

Resolved values must not contain NUL or newlines. The receiver reads them through the
shared `scripts/lib/kstack_env.py` parser (process env over the kstack env file), the
same way `claude-home.py` does today. The logic is a port of `splicedock_url`,
`agy_url` and `herdr_entry`; keep them behaviour-identical and test the equivalence.

### Hub side

`kstack_hub/bundle.py` reads `.rulesync/mcp.jsonc` (strip `//` comments, stdlib JSON)
and emits the four per-harness lists with the transforms render-mcp applies today:

- claude: splicedock `{"type":"http","url":"${KSTACK_SPLICEDOCK_MCP_URL}","headersHelper":"splicedock-headers"}`
- codex: splicedock http + `required: true`, `startup_timeout_sec: 30`,
  `bearer_token_env_var: "SPLICEDOCK_MCP_TOKEN"` (https_only)
- opencode: splicedock http + `headers.Authorization = "Bearer {file:~/.config/splicedock/token}"` (https_only).
  OpenCode's own `{file:...}` syntax is not a kstack placeholder and passes through.
- agy: splicedock as stdio `${HOME}/.local/bin/splicedock-stdio` with arg `${KSTACK_SPLICEDOCK_AGY_URL}`
- herdr (all harnesses): stdio `${KSTACK_NODE}` + `${KSTACK_HERDR_MCP_JS}`, env
  `HERDR_MCP_HC`/`HERDR_MCP_APP` optional; `requires: [KSTACK_HERDR_MCP_JS]`
- graft: static.

Native-shape differences per harness (opencode `type: "remote"|"local"` and `command`
as one array, codex TOML keys) must match what rulesync emits today for the same
input. Pin that with a golden test that runs rulesync once in CI and compares.

### Capability gating (rollout)

Old receivers reject unknown `managed` keys, so the hub must not send `mcp` blindly.
The receiver advertises `preflight.features` (start with `["mcp-v1"]`). The hub's
reconcile reads it from the status preflight and includes `managed.mcp` only when
`mcp-v1` is present; otherwise it omits it and records a non-fatal
`receiver_upgrade_needed` note on the host. Hosts keep the local sync until upgraded.

### Receiver writers (stdlib only, Python 3.10+)

Common rules:

- Ownership in inventory: `mcp: {harness: [names]}`.
  - desired and owned → rewrite if different
  - desired and present but unowned → adopt (overwrite, with backup)
  - owned and no longer desired → remove
  - unowned and not desired → never touched (replaces `config/mcp-app-managed.txt`
    / `mcp_keep.py` on hub-managed hosts: app-managed servers simply stay)
- Lossless: every byte outside the owned server entries is preserved (key order,
  whitespace, comments, CRLF). Reuse the slice approach in `merge.py`.
- Missing file: create it with only the owned key (0600). A 0-byte file is `{}`.
- Malformed file, or an owned key of the wrong type: the whole plan fails before writes.
- Before-state snapshot of each touched file into `backups/<tx>` (0600). Rollback and
  recover restore it like settings files.
- Atomic replace (temp + rename), keep the original mode. Optimistic concurrency: hash
  the file at read; re-hash just before rename; if it changed (a running Claude Code
  rewrote `.claude.json`), redo the merge once, then fail the step if it changed again.
- Status/drift: an owned server whose live value differs from the rendered one is
  drift `mcp_changed`; a missing one is `mcp_missing`.

Per format:

- **JSON** (claude, agy): edit the `mcpServers` object member-by-member.
- **JSONC** (opencode): tokenizer that skips `//` and `/* */` comments and tolerates
  trailing commas on read; same member-level slice edit inside `mcp`. New members are
  written as plain JSON.
- **TOML** (codex): line-based table editor. An owned server is the
  `[mcp_servers.<name>]` header plus any `[mcp_servers.<name>.<sub>]` tables up to the
  next header. Refuse the plan if `mcp_servers` appears as an inline table, a dotted
  key, an array of tables, or if a multi-line string (`"""`/`'''`) is present in the
  file (header detection would be ambiguous). Emit strings (basic, escaped), bools,
  ints, string arrays and `env`-style string maps as a subtable. When `tomllib` exists
  (3.11+), parse the result and assert the owned tables round-trip; on 3.10 skip that.

### Host side

`KSTACK_HUB_OWNS_MCP=1` (same mechanism as `KSTACK_HUB_OWNS_INSTRUCTIONS`) makes
`agents:sync` and `agents:check` skip every `mcp_generate` call and the legacy
`claude/codex mcp remove` loop. Unset stays the default: local render.

### Security boundary

- The hub still cannot name arbitrary files: the four paths are fixed in the receiver.
- A server spec is data the receiver writes into an agent config; an agent later
  executes `command`. That is the same trust the hub already has for hooks
  (`entries`): the signed bundle may define programs agents run. No new capability,
  but say it in PROTOCOL.md.
- No secret ever enters the bundle or the rendered configs: tokens stay in
  `~/.config/splicedock/token` (headersHelper, env var name, OpenCode `{file:}`).
- `.claude.json` stays in `PROTECTED_HOME_PATHS` for mappings.

### Rollout

1. Merge; CI green on linux and Windows.
2. Upgrade the receiver on main-host (`scripts/install-kstack-receiver`) and on the
   laptop (`install-kstack-receiver.ps1`). Manual; the hub cannot upgrade it.
3. Deploy the hub. Hosts report `mcp-v1`, the hub starts sending `managed.mcp`.
4. Set `KSTACK_HUB_OWNS_MCP=1` and `KSTACK_HUB_OWNS_INSTRUCTIONS=1` on each host.
