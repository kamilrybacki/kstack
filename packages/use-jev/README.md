# use-jev

Dedicated MCP server and CLI exposing typed decision tools powered by **Jev** (TypeSafe System One, `jev-latest`).

When mounted behind Splicedock as `name: use_jev` (`type: mcp_proxy`, `transport: streamable_http`), every agent gets:

| Tool | Purpose |
|---|---|
| `use_jev__route_task` | **1-shot batched** routing: decides `model` (role + criticality + tier), execution `host` (main host vs `laptop`), `sensitivity`, and ready `herdr_command` (`hc run --bg [--on <main host>] <template>`) |
| `use_jev__choose_model` | Decides provider, model, effort tier, fallback, reviewer, and escalation (with optional `budget_pressure` per provider) |
| `use_jev__choose_host` | Decides whether a task belongs on the main host (`KSTACK_MAIN_HOST`: homelab Linux, with Ansible, Docker, systemd, NAS) or `laptop` (Windows workstation) or `either` |
| `use_jev__classify_sensitivity` | Fail-closed data sensitivity tier (`open` / `standard` / `restricted`) |
| `use_jev__select_context` | Evaluates conditional context fragments (`[{id, when, content?}]`) in a single batched `noul` request |
| `use_jev__ask` | Low-level typed Jev call (`choice` / `score` / `noul`) with automatic secret redaction |

## Redaction

Every text goes through `redact.py` before it is sent to Jev. It runs
[sito](https://github.com/kamilrybacki/sito) first and then its own patterns. The image contains
sito. Elsewhere `scripts/install-sito.sh` in the root of kstack installs it as `~/.local/bin/sito`;
without it only the patterns run, and the log says so once. `redact.py` is a copy of
`jev/jev_gate/redact.py`: change both, a test in `jev/tests` compares them. The versions of sito in
the `Dockerfile` and in `scripts/install-sito.sh` are compared, too.

## Local development

```bash
uv sync --dev
uv run ruff check src tests
uv run pytest -q
uv run use-jev serve --transport http
```

## Configuration

kstack settings are read from the environment first, then from the shared env file
`${XDG_CONFIG_HOME:-~/.config}/kstack/env`. The file holds one `KEY=VALUE` per line; `#` comments,
blank lines and matching surrounding single or double quotes on the value are handled.

```ini
# ~/.config/kstack/env
KSTACK_MAIN_HOST=main-host
```

A missing required key raises an error that names the key and the file path. Nothing has a
built-in default for it.

## Environment variables

- `KSTACK_MAIN_HOST` — **required for host routing**. herdr machine name of the homelab Linux host (for example `main-host`). Used as the `host` choice, in Herdr launch prefixes (`hc run --bg --on <name>`), and in the Jev host question. Read at call time, so the server still starts without it; calls that need it fail with a clear error. In Kubernetes, set it on the Deployment (`env:`), because the container has no `~/.config/kstack/env`.
- `TYPESAFE_API_KEY` — TypeSafe System One API key (falls back to `~/.config/jev/api_key`)
- `JEV_BASE_URL` — defaults to `https://api.typesafe.ai`
- `JEV_MODEL` — defaults to `jev-latest`
- `USE_JEV_HOST` / `USE_JEV_PORT` — HTTP bind address (defaults to `0.0.0.0:8080`, endpoint `/mcp`, health `/healthz`)
