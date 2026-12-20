# paperdraw

[PaperDraw](https://github.com/xzx34/PaperDraw) (Apache-2.0) vendored into kstack: a harness that draws
research-grade figures and tables for a LaTeX paper. It has no model of its own. An organizer agent runs
independent `claude -p` / `codex exec` calls as "artists", the human picks one drawing, and the pick is refined,
proofread and installed in the paper. Output is vector PDF printed by Chrome.

## Layout

| Path | What |
|---|---|
| `upstream/` | Unmodified PaperDraw at the commit in `UPSTREAM.json`. Never edit it by hand. |
| `MANIFEST.sha256` | sha256 of every file under `upstream/`. The tests and the installer refuse a drifted tree. |
| `installed.py` | kstack's model wiring, installed as `interface/installed.py`. Replaces upstream's Opus ×4 + Astra example. |
| `install.sh` | Copies the tree to `~/.local/share/kstack/paperdraw`, builds the venv, links `~/.local/bin/paperdraw`. |
| `bin/paperdraw` | Launcher: `path`, `skill`, `doctor`, `check`, `py`. |
| `NOTICE.md` | Licences and attribution. |

## Install and use

`npm run packages:install` runs `install.sh` (skip it with `--no-paperdraw`). Then:

```bash
paperdraw doctor      # programs + wiring, runs no model
paperdraw check       # a few short model calls per wired family
paperdraw skill       # the SKILL.md the organizer agent reads
```

Skills stay with Splicedock, so nothing is linked into `~/.claude/skills` or `~/.codex/skills`.
Agents learn about the harness from `.rulesync/rules/65-paperdraw.md`.

Needs Python 3.10+, Chrome or Chromium (`CHROME` overrides the lookup) and, for tables and in-page figures,
`tectonic` or `latexmk`.

## Cost and models

Upstream measured about 200k output and 8.7M input tokens for one Figure 1 with four artists. kstack therefore
defaults to the **Claude family only, on a Sonnet-class model, one conversation at a time**
(`KSTACK_PAPERDRAW_PLACES=1`). `PLACES` caps how many conversations run in parallel; it does **not** set how many
artists a display gets (that is part of the run, see `SKILL.md`), so a low value makes a run slower, not cheaper.
Before a run, state the model, the families and the number of artists and get the operator's approval. Change the
defaults in `~/.config/kstack/env` (`KSTACK_PAPERDRAW_*`, see `config/kstack.env.example`).

## Update upstream

1. Replace `upstream/` with `git archive <commit>` of the new commit; remove `CLAUDE.md`.
2. `python3 packages/paperdraw/manifest.py --write`, edit `UPSTREAM.json`, re-read `NOTICE.md`.
3. `python3 -m pytest -q packages/paperdraw/tests`.

## Tests

```bash
python3 -m pytest -q packages/paperdraw/tests
```
