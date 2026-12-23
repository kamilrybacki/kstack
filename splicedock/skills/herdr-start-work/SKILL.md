---
name: herdr-start-work
description: Start a new piece of work through the herdr orchestrator in the ◈ Orchestrator space. Use when the user (or you) wants work begun in a project space ("zacznij pracę nad…", "odpal agenta do…", "start work on…") instead of doing it in this session.
---

# Start work through the herdr orchestrator

This is the official way to begin work on herdr. You do not pick the space, the agent or the
model yourself: the orchestrator agent in the ◈ Orchestrator space does that (use-jev routing,
quota, reuse of a related agent). You write the brief and hand it over with `work handoff`.

Use `herdr-delegate` instead when the task is a piece of work you are doing now and you want
the placement reported back to you.

## Workflow

1. **Write a self-contained brief.** The agent that ends up doing the work sees only this
   text, never this conversation. Include:
   - **Goal:** one or two sentences, the outcome, not the steps.
   - **Where:** the project (repo or folder) and branch, if known. The orchestrator matches
     the space from this, so name it plainly (`kstack`, `/mnt/…/code/ddu`).
   - **Done when:** checks that prove it (tests pass, PR opened, file exists).
   - **Constraints:** what must not happen (no push to main, no merge, no paid runs,
     files or areas off limits).
   - **Context:** links, issue numbers, file paths. Paths and facts only: never secrets,
     tokens or `.env` contents; reference where a secret lives instead.
   - **Working mode:** nobody is watching the worker's turns, so copy these lines into the brief:

     > Finish the whole task before you end your turn. When you start a major part, change the
     > plan or launch something slow, say so in a sentence next to your next tool call. Treat
     > warnings from other agents, notes and your own earlier plans as claims to check, and
     > report minor side effects without stopping for them. Stop only when nothing can move
     > without a person, or when what blocks you is protected on purpose (an approval, a
     > permission, a paid run, a merge, a publish), and then say what you need. Ask before a
     > destructive or hard-to-reverse step. The constraints above still apply.
2. **Hand it over.**
   ```bash
   work handoff --kind start --task "<brief>"
   ```
   Quote the brief safely (a heredoc into a variable is easiest for multi-line text):
   ```bash
   brief=$(cat <<'BRIEF'
   Goal: …
   Where: …
   Done when: …
   Constraints: …
   Working mode: … (the lines from step 1)
   BRIEF
   )
   work handoff --kind start --task "$brief"
   ```
3. **Read the result.** JSON on stdout:
   - `action: append | queue`: a live orchestrator (`terminal`) got the brief; `queue` means
     it finishes its current turn first.
   - `action: spawn`: no orchestrator was live, so one was started in ◈ Orchestrator with the
     brief as its first message. Check `firstMessageSent` (false: send the brief again with
     `hc send <terminal> "<brief>"` once it is idle) and `attachError` (the agent runs but is
     not pinned into the window; tell the user).
4. **Report** in one line: which orchestrator terminal has the task and how to watch it
   (`hc read <terminal>`, or the ◈ Orchestrator space in the herdr window). Do not wait for
   the work itself; it runs on its own.

## Errors

A failed `work handoff` prints `{error, code, ...}` and exits nonzero. Do not retry blindly:

- `orchestrator_not_ready`: the orchestrator is `blocked` or `error`. It needs a person:
  tell the user to look at the terminals listed in `terminals`. Never `--force`, and do not
  start a second orchestrator around it.
- `no_orchestrator_space`: the herdr window has no ◈ Orchestrator space; tell the user.
- `empty_task`: the brief was empty.

## Do not

- Do not call `work dispatch` yourself to bypass the orchestrator; dispatching is its job.
- Do not hand over tasks that need this session's unsaved state; finish or save it first.
- Do not kill or restart the orchestrator or any terminal you did not start.
