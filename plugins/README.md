# Plugin manifest

`manifest.json` is the declarative, hub-authoritative list of Claude Code and Codex
plugins, marketplaces and pinned npm packages. Third-party plugins are **not
vendored**: they stay upstream, and the manifest only records which ones a host must
have, at which version and commit SHA.

The hub bundles the manifest as `managed.plugins`, so a manifest change is a new
generation. The receiver (`kstack_apply/plugins.py`) diffs it against the host and runs
the `claude plugin` / `codex plugin` / `npm` steps after the file commit. Execution is
gated by the subscription flag `plugins: true`; without it the receiver only reports
drift. See `scripts/kstack_hub/PROTOCOL.md`.

## Schema (version 1)

- `claude.marketplaces` — `name -> {"repo": "owner/repo"}`.
- `claude.plugins` — `plugin@marketplace -> {"enabled", "version", "sha"}`. `version` is
  semver, or a commit-sha prefix for plugins that ship no semver. `sha` is 40 hex or `""`.
- `codex.marketplaces` / `codex.plugins` — the same shape; codex plugins are enabled-only
  and `openai-curated` is implicit.
- Exceptions — a codex marketplace entry `{"unmanaged": true}` (codex only: Claude's
  `enabledPlugins` / `extraKnownMarketplaces` are replaced 1:1, so it is rejected there). The hub never
  adds or removes that marketplace and never installs or removes plugins from it, so a
  host keeps whatever it has there. No plugin may name an unmanaged marketplace.
  `plugins-capture.py` keeps existing unmanaged entries when it rewrites `--output`.
- `npm` — `name -> {"version": "x.y.z", "bin": [...]}`, installed with exact pins.

## Regenerate from a live host

```bash
python3 scripts/plugins-capture.py --output plugins/manifest.json
```

The capture is read-only. It reads `installed_plugins.json`, `known_marketplaces.json`,
the `enabledPlugins` / `extraKnownMarketplaces` keys of `~/.claude/settings.json` and the
`[plugins.*]` tables of `~/.codex/config.toml`. It never reads plugin option values or
auth files, and never writes `installPath` (it holds the home directory) into the
manifest. Existing npm pins are kept unless you pass `--npm name@version[:bin,bin]`.
Review the diff before committing: the manifest is what every subscribed host converges to.

Bulk of the reusable skills (design set, tdd, review, deep-research, grill-me, …) come
from these plugins — that is why `~/.claude/skills/` is mostly symlinks into plugin
caches. kstack does not manage skills itself; they are served by Splicedock.
