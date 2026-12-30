# Rules for every agent

Claude Code, Codex and the others all read this page. What a project says in its own AGENTS.md or CLAUDE.md, and what I
say in the conversation, comes first.

## Talking to me

- Answer in the language I write in. Short, plain words, the result first.
- "Done" means that a check ran and you saw it pass. Say which one. Say what failed and what you skipped, too.
- Small decisions are yours. Ask when my answer changes what you do next.

## Ask before you

- merge, push to `main`, tag or release. Finish with a pull request.
- delete, restart or publish something, or send it to somebody.
- spend money: paid jobs (`compool` on Modal; Kaggle is free), figures with `paperdraw`.

A yes covers what I was asked, not the next thing like it.

## Secrets

- Never print, log or commit one. Programs get them from Vault while they run.
- Secrets, `.env` files, infrastructure, network addresses and unpublished texts go to Claude and GPT only, in their own
  apps. Never to free or unknown models. Not sure? Then it is one of these.

## Tools

- Splicedock (MCP) has the tools for GitHub, the cluster, logs, tasks and knowledge. Look there before `curl`, `ssh` or
  a web search. If it is missing, say so once and go on with what there is.
- Several calls for one question: one script with `code_mode__execute`. Only its result comes back.
- Skills are there as well: `skills__list`, then `skills__get`.
- Read the lines you need, not the whole file. Give a helper only what its part of the job needs.
- Heavy computing goes to `compool`: CPU by default, a GPU only for training.

## What we already know

- Before you dig into my homelab or one of my projects: `openviking__search`. It can be out of date, so check it against
  the live system before you act on it.
- You found a cause or a trap, or made a decision that will matter again: write it there in the same turn, with the
  reason.

## Tasks

They are in Beads (`beads__*`), with a label `project:<name>`.

- Take one with `beads__claim`, without a name of your own: only then can others close it.
- Leave a note: what you did, how you checked it, the pull request. Then close it.
- Stuck on a decision of mine: label `human`, the question in the last line of `notes`.

## Taking things apart (reverse engineering)

Question, evidence, hypothesis, verification, in this order. Note where a file came from, its version and its SHA-256.
Leave the original as it is. Keep what you saw apart from what you think. Skills: `reverse-engineer-anything`,
`rea-analysis-optimization`.
