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
| `hooks/` | `registry.json`: one list of hooks, synced into Claude Code, Codex, Pi and opencode by `scripts/hooks-sync.py`. `systemd/` re-syncs it when the file changes. |
| `jev/` | `jev-bridge` (formerly `jev-gate`): Jev auto-route, conditional instruction fragments, budget and sensitivity routing. |
| `splicedock/` | Client side of the Splicedock MCP hub: header helper, token sync, Codex wrapper. `skills/` holds skill sources (`herdr-orchestrator`, and `herdr-start-work` / `herdr-delegate` for handing work to it); they are uploaded to the hub by hand, nothing here publishes them. |
| `plugins/` | Hub-authoritative plugin manifest (`manifest.json`) and its capture script. |
| `opencode/`, `pi/`, `opencode.json` | Config for opencode and Pi. |
| `packages/herdr-work/` | `work`: stateless JSON CLI (`snapshot`, `dispatch`, `handoff`, `delegate`, `limits`) behind the herdr orchestrator agent. TypeScript. |
| `herdr/` | herdr-core templates and config, plus `agent-trust`: pre-accepts Claude Code / Codex folder trust so spawned agents never stop on the trust dialog. Run at every agent launch and every 2 min by a user timer. |
| `packages/herdr-handoff/` | Thread handoff between harnesses over herdr; CLI, hooks and MCP server. TypeScript. |
| `packages/use-jev/` | MCP server that turns Jev typed decisions into routing (model, host, context, sensitivity). Python, runs in-cluster. |
| `runtime/` | kstack runtime: Agent Skills (kplan, kverify, kretro, editorial…), versioned JSON Schema contracts and the Python/uv engine that runs a blueprint locally or through herdr and records evidence. Formerly a separate local working copy. See `runtime/README.md` (Polish). |
| `config/` | `kstack.env.example`: the site config keys. Real values live outside the repo. |
| `scripts/` | Bootstrap, sync, check and install scripts. |

## Install on a new machine

```bash
git clone https://github.com/kamilrybacki/kstack ~/Code/kstack
cd ~/Code/kstack
mkdir -p ~/.config/kstack && cp config/kstack.env.example ~/.config/kstack/env
$EDITOR ~/.config/kstack/env  # fill in your hosts and URLs
npm run agents:bootstrap      # prerequisites, plugins, graft, jev, rules, MCP, hooks, secrets
npm run packages:install      # build herdr-work + herdr-handoff, link `work` and `agent-trust`,
                              # herdr-core templates, user systemd units (hooks sync, agent-trust)
```

Both are idempotent. Re-run them after every `git pull`.

Everyday commands:

```bash
npm run agents:sync     # render rules + MCP, copy skills and claude-home
npm run hooks:sync      # apply hooks/registry.json to every harness
npm run agents:check    # verify live files match the repo
```

## Site config

The repo shows the structure; the values of one site live in
`${XDG_CONFIG_HOME:-~/.config}/kstack/env` (`KEY=VALUE`). An environment variable of
the same name wins. A missing required key stops the tool with an error that names
the key and the file. Keys are listed in `config/kstack.env.example`. Readers:
`scripts/lib/kstack_env.py`, `scripts/lib/kstack-env.sh`, and a `kstack-config`
module in each package. In-cluster `use-jev` needs `KSTACK_MAIN_HOST` in its Deployment.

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
