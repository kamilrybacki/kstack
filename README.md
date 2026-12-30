<p align="center">
  <img src=".github/assets/kstack.png" alt="KSTACK" width="640">
</p>

# What my coding agents share

I work with Claude Code, Codex and a few others. This is what they have in common: one page of rules, a set of skills, a
way to hand work from one to the next, and proof before anything counts as done.

| Part | What it is |
|---|---|
| [Rules](RULES.md) | One page that every agent reads. I change it once. |
| [Skills](runtime/README.md#skills) | 33 instructions: plan a feature, test it, review it, write about it. |
| [Engine](runtime/README.md) | Takes an agent through a case step by step. A step without proof does not count. |
| [herdr-handoff](packages/herdr-handoff/README.md) | Hands a conversation from one agent to another, with only the turns it has not seen. |
| [use-jev](packages/use-jev/README.md) | Small decisions in a moment, as an MCP server: which model, which machine, how sensitive. |
| [paperdraw](packages/paperdraw/README.md) | Installs PaperDraw: figures for papers, drawn by models, picked by a person. |
| [herdr](herdr/README.md) | How each agent starts in a terminal that stays alive. |

## Try it

You need Git, [uv](https://docs.astral.sh/uv/) and Python 3.11+. No model account, and nothing outside the folder changes.

```bash
git clone https://github.com/kamilrybacki/kstack.git
cd kstack/runtime
uv run --frozen kstack route "Implement feature: CSV export"
```

`steps` in the answer are the skills for this job, in order:

```text
kplan → kimpact → kcontext → kimplement → ktest → kverify → kretro
```

## Take what you need

Each part works without the others.

- **Rules**: change what does not fit you, then link the page to where your agent looks. That is
  `~/.claude/CLAUDE.md` for Claude Code and `~/.codex/AGENTS.md` for Codex.
- **Skills**: copy a folder from [runtime/skills](runtime/skills) to `~/.claude/skills`, or let
  [Splicedock](https://github.com/kamilrybacki/splicedock) serve all of them.
- **Programs**: each package has its own README. Tags like `use-jev-v0.1.4` build images,
  `ghcr.io/kamilrybacki/<package>:<version>`.

Until December 2026 there was more here: a hub that copied files to machines, hooks for a program I no longer use, and 56
more skills. All of it is in the tag [archive/2026-12-30](https://github.com/kamilrybacki/kstack/tree/archive/2026-12-30).

## License

[MIT](LICENSE). PaperDraw is not in this repository and has licences of its own ([notice](packages/paperdraw/NOTICE.md)).
