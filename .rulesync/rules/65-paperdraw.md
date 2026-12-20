---
root: true
targets: ["claudecode", "codexcli"]
description: "PaperDraw: scientific and technical figures and tables for LaTeX papers (paperdraw launcher, quota-heavy)"
globs: ["**/*"]
---

## Scientific figures: PaperDraw

`paperdraw` (vendored in kstack `packages/paperdraw`, installed by `npm run packages:install`)
draws research-grade figures and tables for a LaTeX paper as vector PDF. It has no model of its
own: it runs `claude -p` / `codex exec` calls as artists, and a person picks the drawing.

- **When to use it:** the operator asks for a figure or table for a paper (a paper's Figure 1,
  pipeline or architecture diagram, results table). Not for slides, logos or stylistic art.
- **Read the guide first:** `cat "$(paperdraw skill)"` and follow it. It is not a Splicedock
  skill and is not linked into `~/.claude/skills`; do not link it there.
- **Check the host:** `paperdraw doctor` runs no model. Missing Chrome or `tectonic`/`latexmk`
  means stop and tell the operator.
- **Ask before any run.** A figure costs millions of input tokens. Defaults are the Claude family
  on a Sonnet-class model, one conversation at a time (`KSTACK_PAPERDRAW_*` in
  `~/.config/kstack/env`; `PLACES` is a parallelism cap, not an artist count). Before a run tell the
  operator the model, the families and how many artists SKILL.md will commission, and wait for a yes.
  Never raise the model, the artist count or add the GPT family on your own, and never run `paperdraw check` unasked
  (it spends quota).
- **Unpublished manuscripts and data are restricted** (see the Jev sensitivity rules): first-party
  frontier models only, no cheap or open endpoints, no extra families without the operator's say.
