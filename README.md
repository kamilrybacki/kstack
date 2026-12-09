# kstack

My stack of agentic dev thingamajigs: the whole harness around Claude Code, Codex,
Pi and opencode on my machines, in one repo.

It replaces the agent parts of `dotfiles` and the single-purpose repos
`herdr-work`, `herdr-handoff` and `use-jev`. Their full git history was imported,
so `git log -- packages/use-jev` and `git blame` still work.

## Layout

| Path | What it is |
|------|------------|
| `.rulesync/` | Source of truth for every agent's instruction file and MCP config. Rendered by [rulesync](https://github.com/dyoshikawa/rulesync). See `.rulesync/AGENTS-SYNC.md`. |
| `claude-home/` | Files copied into `~/.claude`: global rules, settings fragment, hook scripts, per-host overrides. |
| `skills/` | Claude Code skills, copied to `~/.claude/skills` by `agents:sync`. |
| `hooks/` | `registry.json`: one list of hooks, synced into Claude Code, Codex, Pi and opencode by `scripts/hooks-sync.py`. `systemd/` re-syncs it when the file changes. |
| `jev/` | `jev-bridge` (formerly `jev-gate`): Jev auto-route, conditional instruction fragments, budget and sensitivity routing. |
| `splicedock/` | Client side of the Splicedock MCP hub: header helper, token sync, Codex wrapper. |
| `plugins/` | Claude Code plugin and marketplace list, restored by `plugins/restore.sh`. |
| `opencode/`, `pi/`, `opencode.json` | Config for opencode and Pi. |
| `packages/herdr-work/` | `work`: deterministic task orchestrator (Beads queue, use-jev routing, herdr dispatch). TypeScript. |
| `packages/herdr-handoff/` | Thread handoff between harnesses over herdr; CLI, hooks and MCP server. TypeScript. |
| `packages/use-jev/` | MCP server that turns Jev typed decisions into routing (model, host, context, sensitivity). Python, runs in-cluster. |
| `scripts/` | Bootstrap, sync, check and install scripts. |

## Install on a new machine

```bash
git clone https://github.com/kamilrybacki/kstack ~/Code/kstack
cd ~/Code/kstack
npm run agents:bootstrap      # prerequisites, plugins, graft, jev, rules, MCP, hooks, secrets
npm run packages:install      # build herdr-work + herdr-handoff, link `work`, user systemd units
```

Both are idempotent. Re-run them after every `git pull`.

Everyday commands:

```bash
npm run agents:sync     # render rules + MCP, copy skills and claude-home
npm run hooks:sync      # apply hooks/registry.json to every harness
npm run agents:check    # verify live files match the repo
```

Secrets never live here. Tokens come from Vault at bootstrap time, or from the
command `bootstrap` prints when Vault is not reachable.

## Packages and releases

Each package keeps its own toolchain and lockfile. CI runs only for the paths that
changed (`.github/workflows/`).

| Package | Test | Release |
|---------|------|---------|
| `use-jev` | `uv run pytest` | tag `use-jev-vX.Y.Z` builds `ghcr.io/kamilrybacki/use-jev:vX.Y.Z` |
| `herdr-handoff` | `npm test` | tag `herdr-handoff-vX.Y.Z` builds `ghcr.io/kamilrybacki/herdr-handoff:vX.Y.Z` |
| `herdr-work` | `npm test` | none, runs from the checkout |
| `jev` | `python -m pytest jev/tests` | none, runs from the checkout |
