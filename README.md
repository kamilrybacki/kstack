<p align="center">
  <img src=".github/assets/kstack.png" alt="KSTACK" width="640">
</p>

<h1 align="center">One harness for four coding agents</h1>

<p align="center">
  Share rules across <b>Claude Code, Codex, Pi and OpenCode</b>.<br>
  Route work through Herdr. Keep the tests, reviews and decisions behind each change.
</p>

<p align="center">
  <a href="https://github.com/kamilrybacki/kstack/actions/workflows/runtime.yml"><img alt="Runtime CI" src="https://github.com/kamilrybacki/kstack/actions/workflows/runtime.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/kamilrybacki/kstack/actions/workflows/harness.yml"><img alt="Harness CI" src="https://github.com/kamilrybacki/kstack/actions/workflows/harness.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/kamilrybacki/kstack/actions/workflows/herdr.yml"><img alt="Herdr CI" src="https://github.com/kamilrybacki/kstack/actions/workflows/herdr.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/kamilrybacki/kstack/actions/workflows/use-jev.yml"><img alt="Jev CI" src="https://github.com/kamilrybacki/kstack/actions/workflows/use-jev.yml/badge.svg?branch=main"></a>
</p>

<p align="center">
  <a href="#try-it-locally">Quick start</a> &nbsp;·&nbsp;
  <a href="#follow-a-change">Workflow</a> &nbsp;·&nbsp;
  <a href="runtime/EXPANSIONS.md">Skills</a> &nbsp;·&nbsp;
  <a href="#set-up-a-host">Install</a> &nbsp;·&nbsp;
  <a href="#repository-map">Repo map</a>
</p>

---

Start a task in Claude Code, hand it to Codex and keep the original acceptance criteria in view. **kstack** brings the shared rules, terminal handoffs and verification tools into one repository. Each runtime job records the candidate revision, the checks it ran and the decision that followed.

## Try it locally

You can preview a workflow with Git, [uv](https://docs.astral.sh/uv/) and Python 3.11+. This example uses the local catalog. It runs without a model account, an MCP server or changes to your agent settings.

```bash
git clone https://github.com/kamilrybacki/kstack.git
cd kstack/runtime
uv sync --frozen --dev
uv run --frozen kstack route "Implement feature: CSV export"
```

Look for `kimplement` in `selected`. The `steps` field shows the route for this request.

```text
kplan → kimpact → kcontext → kimplement → ktest → kverify → kretro
```

Try `uv run --frozen kstack plan` to inspect the verification blueprint. It prints the pinned package digest, required inputs and repair limits. Both commands are previews.

## Follow a change

Say the parser accepts pasted JSON on Linux but reports the wrong line number for a file with mixed line endings. Here’s what a live TypeScript job looks like.

| Stage | What happens | What you can inspect |
| :--- | :--- | :--- |
| **Scope** | The host records the expected line number, allowed files and integration tests. | `scope.json` |
| **Implement** | An author edits an isolated copy of the parser and its tests. | Baseline and candidate snapshots |
| **Check** | The host runs the project checks, including Vitest, against that revision. | `checks0.json` |
| **Review** | A model from a different provider checks the candidate against the criteria and test results. | `verdict0.json` and `gate0.json` |
| **Replay** | The runtime replays recorded decisions without calling the models again. | `bundle/` and `receipt.json` |
| **Deliver** | With `apply` enabled, the host checks the baseline again, applies the accepted patch and runs integration tests in the target project. | `delivery.json` |

The gate can return **ACCEPT**, **REPAIR**, **BLOCKED** or **STOP**. An accepted candidate can still fail integration. Check the delivery result before calling the change done.

> [!NOTE]
> The current Herdr driver supports the TypeScript and Vitest route above. The wider skill catalog also covers planning, visual review and editorial work. Live cases fetch instructions from the active Splicedock profile and stop if a required bundle is missing or fails verification.

**Runtime guides** · [Routing and MCP](runtime/docs/routing.md) · [Herdr jobs](runtime/docs/herdr.md) · [Verification](runtime/docs/runtime.md) · [Human review](runtime/docs/hitl.md) · [Writing and voice](runtime/docs/editorial.md)

The runtime guides are in Polish. For the full index, start with the [runtime README](runtime/README.md).

## Set up a host

This is my workstation setup. The full install needs a configured Splicedock endpoint, Bash, Claude Code, Node.js with npm, Python 3, jq, Git and curl. Use Linux or macOS. To explore the runtime alone, use the [local preview](#try-it-locally).

> [!IMPORTANT]
> Review the [bootstrap script](scripts/bootstrap-agent-host.sh) and [package installer](scripts/install-packages.sh) first. They update live agent settings, install hooks and link commands into your home directory. The default install also enables user services, including automatic folder trust for Claude Code and Codex.

### Windows

Use WSL2 for the full installer. Install the prerequisites **inside the Linux distribution** and run the commands from its shell. Native Windows can run the Python preview above.

### 1. Configure the machine

Start in the repository root, typically `~/Code/kstack`. Keep the checkout in a stable location because installed commands and services link back to it.

```bash
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/kstack"
mkdir -p "$config_dir"
cp -n config/kstack.env.example "$config_dir/env"
${EDITOR:-vi} "$config_dir/env"
```

Check the [configuration template](config/kstack.env.example) for required keys. Environment variables override the file. Bootstrap retrieves tokens from Vault when available and prints the follow-up command otherwise. Keep credentials and machine-specific values out of Git.

### 2. Install the harness

```bash
npm run agents:bootstrap
npm run packages:install
npm run agents:check
```

On macOS or a host without systemd, replace the second command with `npm run packages:install -- --no-systemd`. The installers are idempotent, so you can run them again after pulling updates.

### 3. Hand work to Herdr

With a running Herdr orchestrator and a configured project space, send a self-contained brief. This command **starts real work**.

```bash
work handoff --kind start --task "In kstack, inspect the runtime test suite. Report one uncovered edge case with file references. Read only."
```

The response identifies the orchestrator terminal. A handoff confirms placement of the brief. Check the worker’s report for the outcome. See [herdr-work](packages/herdr-work/README.md) for dispatch and delegation.

<details>
<summary><b>Everyday sync commands</b></summary>

| From the repository root | Use it to |
| --- | --- |
| `npm run agents:sync` | Render shared rules and MCP configuration, then sync agent files. |
| `npm run hooks:check` | Check hook configuration without applying changes. |
| `npm run hooks:sync` | Apply the hook registry to the configured agents. |
| `npm run agents:check` | Compare live files with the checkout. |

</details>

## Repository map

| I want to… | Start here |
| :--- | :--- |
| Change what agents read | [Shared rules](.rulesync/rules/) · [Rulesync guide](.rulesync/AGENTS-SYNC.md) · [MCP configuration](.rulesync/mcp.jsonc) |
| Configure an agent | [Claude Code](claude-home/) · [Pi](pi/) · [OpenCode](opencode/) · [Plugin manifest](plugins/manifest.json) |
| Run a check at the right moment | [Hook registry](hooks/registry.json) · [Sync script](scripts/hooks-sync.py) |
| Route by model, budget or sensitivity | [Jev bridge](jev/) · [use-jev MCP server](packages/use-jev/README.md) |
| Draw a figure for a paper | [PaperDraw package](packages/paperdraw/README.md) |
| Move work between agents | [Herdr templates](herdr/templates/) · [Work CLI](packages/herdr-work/) · [Thread handoff](packages/herdr-handoff/README.md) |
| Find a skill or change a quality gate | [Skill catalog](runtime/skills/) · [Schemas](runtime/schemas/) · [Runtime engine](runtime/kstack/) |
| Connect to Splicedock | [MCP clients](splicedock/) · [Orchestrator skills](splicedock/skills/) |
| Distribute host configuration | [Hub](hub/) · [Bundle builder](scripts/kstack_hub/) · [Local installer](scripts/kstack_apply/) |

Skill sources live in Git. Publishing them to Splicedock is a separate step. When updating a pinned verification package, deploy the matching runtime and bundles together.

## Tests and releases

Run each command from the directory in the first column. [GitHub Actions](.github/workflows/) selects jobs by changed paths.

| Directory | Checks | Release |
| :--- | :--- | :--- |
| [runtime](runtime/) | `uv run --frozen ruff check` and `uv run --frozen python -m pytest -q` | [Build the skill bundle](runtime/docs/routing.md) |
| [packages/herdr-work](packages/herdr-work/) | `npm test` | Runs from the checkout |
| [packages/herdr-handoff](packages/herdr-handoff/) | `npm test` | `herdr-handoff-vX.Y.Z` |
| [packages/use-jev](packages/use-jev/) | `uv run pytest` | `use-jev-vX.Y.Z` |
| [packages/paperdraw](packages/paperdraw/) | `python3 -m pytest -q packages/paperdraw/tests` | Vendored upstream, no tag |
| Repository root | `python3 -m pytest -q jev/tests scripts/tests` | Runs from the checkout |

The two package tags above publish images to `ghcr.io/kamilrybacki/<package>:vX.Y.Z`. The in-cluster `use-jev` deployment requires `KSTACK_MAIN_HOST`.

<details>
<summary><b>Where did the old repositories go?</b></summary>

This monorepo brings together the agent configuration from `dotfiles`, the runtime and the former `herdr-work`, `herdr-handoff` and `use-jev` repositories. Their imported histories are available through `git log -- packages/use-jev` and `git blame`.

</details>
