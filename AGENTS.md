# Working in this repository

Public. What my agents share: a page of rules, their skills, the engine behind the skills and three programs.

| Path | What | Where it is used |
|---|---|---|
| `RULES.md` | rules for every agent, one page | Ansible links it as `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md` |
| `runtime/skills/` | the skills | Splicedock serves them |
| `runtime/kstack/`, `runtime/packages/core/` | the engine: a case step by step, with proof for every step | other projects install it from here |
| `packages/herdr-handoff/` | moves a conversation from one agent to another | image, runs in my cluster |
| `packages/use-jev/` | quick typed decisions | image, runs in my cluster |
| `packages/paperdraw/` | installs PaperDraw | `install.sh` |
| `herdr/` | how `hc` starts agents | linked on the machines |

A merge changes nothing by itself. The machines and Splicedock use a commit that my homelab repository pins, the cluster
uses tagged images.

## Rules

- **Public.** No secrets, no private e-mail addresses, no real host names, IP addresses, domains or mount paths. A site's
  settings come from the environment or `~/.config/kstack/env`; the README of each package lists its keys. Examples use
  `main-host`, `*.example.invalid` and `10.0.0.x`.
- **Other projects import the engine**: `kstack.engine`, `kstack.dock`, `kstack.flows` and `kstack_core`. Keep these
  names and what they return.
- **Skills**: how to change, add or remove one is in [runtime/README.md](runtime/README.md#changing-a-skill). `kverify`
  and `kperf` are pinned by checksum.
- **Keep it small.** `RULES.md` stays on one page. A skill that only says what a model does anyway does not belong here.
- **Releases** are tags with the name of the package in front (`use-jev-v0.1.4`). A bare `v*` tag builds nothing.
- Conventional commits and pull requests. Never push to `main`.

## Tests

| Where | Command |
|---|---|
| here | `python3 -m pytest -q tests` |
| `runtime/` | `uv run --frozen ruff check && uv run --frozen python -m pytest -q` |
| `packages/use-jev/` | `uv run ruff check src tests && uv run pytest -q` |
| `packages/herdr-handoff/` | `npm ci && npm test` |
| `packages/paperdraw/` | `python3 -m pytest -q tests` |
