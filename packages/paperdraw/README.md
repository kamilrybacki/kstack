# paperdraw

Installs [PaperDraw](https://github.com/xzx34/PaperDraw) (Apache-2.0), a harness that draws research-grade figures and
tables for a LaTeX paper. It has no model of its own. An organizer agent runs independent `claude -p` / `codex exec`
calls as "artists", a person picks one drawing, and the pick is refined, proofread and put into the paper. The result is
vector PDF printed by Chrome.

```bash
bash packages/paperdraw/install.sh
paperdraw doctor      # programs and settings, runs no model
paperdraw check       # a few short model calls per family
paperdraw skill       # the SKILL.md that the organizer agent reads
```

Needs Python 3.10+, Chrome or Chromium (`CHROME` overrides the lookup) and, for tables and in-page figures, `tectonic`
or `latexmk`.

| File | What |
|---|---|
| `UPSTREAM.json`, `MANIFEST.sha256` | which commit of PaperDraw, and the checksum of every file in it |
| `upstream.py` | downloads that commit; writes nothing when one file differs |
| `installed.py` | which models draw. Goes to `interface/installed.py`, instead of upstream's example with four Opus artists |
| `install.sh` | puts both into `~/.local/share/kstack/paperdraw`, builds the venv, links `~/.local/bin/paperdraw` |
| `NOTICE.md` | licences |

## Cost

Upstream measured about 200k output and 8.7M input tokens for one Figure 1 with four artists. The default here is
therefore the **Claude family only, on a Sonnet-class model, one conversation at a time**. Before a run, say the model,
the families and the number of artists, and wait for a yes. Change the defaults in `~/.config/kstack/env`:

| Key | Values | Default |
|---|---|---|
| `KSTACK_PAPERDRAW_FAMILIES` | `claude`, `gpt` or `both` | `claude` |
| `KSTACK_PAPERDRAW_CLAUDE_MODEL` | model for `claude -p` | `sonnet` |
| `KSTACK_PAPERDRAW_GPT_MODEL` | model for `codex exec` | `gpt-6.3-terra` |
| `KSTACK_PAPERDRAW_PLACES` | conversations at the same time, 1-4. Fewer is slower, not cheaper | `1` |
| `KSTACK_PAPERDRAW_HOME` | where it is installed | `~/.local/share/kstack/paperdraw` |
| `KSTACK_BIN_DIR` | where the command goes | `~/.local/bin` |

The last two are read from the environment only, by `install.sh`.

## A newer PaperDraw

1. Put the new commit into `UPSTREAM.json`.
2. `python3 packages/paperdraw/upstream.py "$(mktemp -d)" --write`, then read what changed there and in `NOTICE.md`.
3. `python3 -m pytest -q packages/paperdraw/tests`
