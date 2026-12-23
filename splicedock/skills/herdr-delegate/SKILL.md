---
name: herdr-delegate
description: Delegate a piece of your current work to another agent through the herdr orchestrator in the ◈ Orchestrator space, and get told where it went. Use when you are inside a herdr terminal and want work done in parallel or in another project ("oddeleguj…", "zleć to…", "delegate this…").
---

# Delegate through the herdr orchestrator

Use this when a task is part of what you are doing and should run elsewhere: another
project, a parallel track, or a different kind of agent. The orchestrator in ◈ Orchestrator
picks the space and the agent (reusing a related one when it can) and, with `--reply`,
sends you one line saying where the task went.

For new top-level work that nobody is waiting on, use `herdr-start-work`.
For a subtask that must stay a child of your terminal in your own folder (so that
`hc wait --children` covers it), use `work delegate "<subtask>" --parent <task id>`
instead; it does not go through the orchestrator.

## Workflow

1. **Check you are in herdr.** `echo "$HC_TERMINAL_ID"` must print an address (`t…`). If it
   is empty, you are not in a herdr terminal: use `herdr-start-work` (no reply possible).
2. **Write a self-contained brief** (same rules as `herdr-start-work`: goal, where, done
   when, constraints, context, working mode; no secrets). Add **Report:** what the worker should produce
   for you (a PR link, a file, a summary in its terminal).
3. **Hand it over with a reply address.**
   ```bash
   work handoff --kind delegate --reply --task "$brief"
   ```
   `--from` defaults to `$HC_TERMINAL_ID`. The orchestrator gets a header
   `[work handoff] kind=delegate from=<you> reply=yes` and the brief.
4. **Carry on.** Do not poll. The orchestrator types one line into your terminal when it has
   placed the task: `[work placed] <action> <terminal> in <space>` (or a failure). From then
   on, follow the worker directly: `hc read <terminal>` for progress, `hc wait <terminal>`
   to block until its turn ends.
5. **Check the result yourself** before you rely on it: read the worker's output, the PR or
   the files. A placed task is not a finished task.

## Errors

Same codes as `herdr-start-work`; in addition:

- `missing_from`: `--reply` without `$HC_TERMINAL_ID` or `--from`. Drop `--reply` or pass
  `--from <your terminal>`.

Never `--force` a send and never kill or restart terminals you did not start.
