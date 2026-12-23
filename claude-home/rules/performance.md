# Performance Optimization

## Model Selection Strategy

Model and vendor choice is owned by the **Jev auto-route** (see "Jev Decision Layer" in
`~/.claude/CLAUDE.md`). When a route is injected, follow it. Do not pick a bigger model on
your own judgment.

- **The thread itself runs on Sonnet.** Opus is only for design work the route marks T3.
- **Tiers:** T1 Haiku / Luna / flash, T2 Sonnet / Terra, T3 Opus / Sol high.
  T4 (Astra, Fable, xhigh/max) always asks the operator first.
- **Research and analysis are not automatically Opus.** Ordinary research (docs lookups,
  "how does X work", comparisons) is T2 and may go cross-vendor (GPT Terra) per the route.
- **Cross-vendor is the default for review.** Implementation done by Claude is reviewed by
  GPT (codex), and the other way round.
- **Subagent model:** a native `Agent` call must not ask for a model above the routed tier.
  Leave `model` unset for T1/T2 work (the default subagent model is Haiku).

## Context Window Management

Avoid last 20% of context window for:
- Large-scale refactoring
- Feature implementation spanning multiple files
- Debugging complex interactions

Lower context sensitivity tasks:
- Single-file edits
- Independent utility creation
- Documentation updates
- Simple bug fixes

## Effort and thinking

On Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.2 and newer models thinking cannot be turned
off, and effort (`/effort`) is what changes how much the model thinks. Their default is
`medium`; raise it only when a task shows it needs more. Nonzero `MAX_THINKING_TOKENS`
budgets are ignored on adaptive-reasoning models.

Use Plan Mode and several critique rounds only for work the route marks as design at T3.

## Build Troubleshooting

If build fails:
1. Analyze error messages
2. Fix incrementally
3. Verify after each fix
