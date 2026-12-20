# AGENTS.md — kstack

## Purpose

The agent harness for my machines: instructions, skills, hooks, Jev routing,
Splicedock clients, plus the herdr and use-jev packages. Public repo.

## Rules for agents working here

- **Public repo.** Never commit secrets, tokens, internal hostnames with credentials,
  or private email addresses. Secrets come from Vault at runtime.
- **No site values.** Real hostnames, IPs, domains, SSH targets and mount paths go in
  `~/.config/kstack/env`, never in the repo. Code reads them through the kstack config
  readers; tests and docs use fixtures (`main-host`, `*.example.invalid`, `10.0.0.x`,
  `/mnt/nas/code`). Add every new key to `config/kstack.env.example`.
- **Live config.** Symlinks in `~/.local/bin`, `~/.config/jev/fragments`, user systemd
  units and hook commands in `~/.claude/settings.json` point into this checkout at
  `~/Code/kstack`. Moving or renaming a file can break a running harness. Grep
  `hooks/registry.json`, `jev/install.sh`, `splicedock/install.sh` and
  `scripts/install-packages.sh` before you move anything.
- **Instruction text** is edited in `.rulesync/rules/`, never in the rendered files
  (`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, Pi). Run `npm run agents:sync` after.
- **Hooks** are declared once in `hooks/registry.json`. Do not hand-edit hook entries
  marked as managed in harness configs. The marker `dotfiles-hooks-registry` and the
  state dir with that name are kept on purpose: renaming them orphans installed hooks.
- **Packages** are independent. Run each package's tests from its own directory:
  `packages/use-jev`: `uv run ruff check src tests && uv run pytest -q`;
  `packages/herdr-*`: `npm test`; `packages/paperdraw`: `python3 -m pytest -q packages/paperdraw/tests`
  (vendored upstream, pinned by `UPSTREAM.json` + `MANIFEST.sha256`, no release tag); root: `python3 -m pytest -q jev/tests scripts/tests`.
- **Releases** are tags with a package prefix (`use-jev-v0.1.3`). A bare `v*` tag
  builds nothing.
- Conventional commits. Never push to `main` without being asked.
