# Agent Orchestration

## When to delegate

Delegation follows the **Jev auto-route**, not reflex. A subagent costs a context rebuild,
a summary hand-off and its own tokens.

- **Do it inline** when the task is a handful of tool calls, a lookup with a known target,
  or a single-file edit.
- **Delegate** when the route says so (implement / review / mechanical roles), when work is
  genuinely independent and long, or when answering means reading across many files and
  only the conclusion matters.
- **Use the routed target.** In T3 threads use `mcp__t3-code__delegate_task`; in herdr
  terminals use `hc run --bg`. Use the vendor, model and effort the route names. A native
  `Agent` call must not exceed the routed tier.
- **Give a small, purpose-built brief.** Never hand over the full transcript.

## Parallel work

Run independent delegated tasks in parallel only when each one would be delegated anyway.
Do not split a small task into several agents just to parallelise it.

## Review

- Code review is cross-vendor by default (Claude implements, GPT reviews, or the reverse).
  Trivial changes skip review.
- Multi-perspective review (security, consistency, redundancy) is for critical changes only,
  never by default.

## Available agent types

There are no custom agents in `~/.claude/agents/`. Use the built-in types (`Explore`,
`general-purpose`, `Plan`) and plugin agents (`caveman:cavecrew-*`, `codex:codex-rescue`).
