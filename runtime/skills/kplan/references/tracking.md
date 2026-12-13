# One task authority per project

Read optional project file `kstack.json`. Example configuration:

```json
{"tracker":{"kind":"auto","scope":null,"fallback":"local"},"review":{"cross_provider":"preferred"}}
```

These are instructions for the agent. Accept kind auto, local, beads or a named project adapter. Scope identifies a project or repo. Respect project instructions and explicit user choices. Never infer scope from account defaults. In auto mode reuse an existing binding, then prefer a configured project tracker with verified access. Discover Beads MCP, .beads, issue tracker conventions or local task files. Confirm scope with a read. If several plausible trackers conflict, ask once. A globally available tool alone proves no binding.

Use existing IDs. Before creating, search by scope + stable slice key. Save goal, acceptance IDs and checks, blockers, status, evidence links and review outcome in the task or a linked note. Re-read after writes. For Beads use ready/show, create, dep, claim, note/comment and close via available tools. For another adapter map list/get/create/link/claim/update/close to its capabilities. If no atomic claim, serialize assignments. If blocked by policy or a previously bound tracker goes offline, keep a pending change summary and reconcile by ID after recovery. Never fork the ledger or retry an uncertain create blindly. With planning-only authority return drafts for external writes.

If no binding exists and no usable project tracker exists, create a local ledger in a writable project unless fallback is disabled or the request is read-only. Run from project root with SCRIPT pointing to this skill's scripts/ledger.py. Keep the DB local, outside tracked artifacts. Use one working directory per shared DB. Pass --db PATH before the command to share an explicitly chosen path across worktrees.

```text
python SCRIPT add T1 "AC1 Filtered export, 3 of 10 → 3 rows, test_export"
python SCRIPT add T2 "AC2 Empty export → header only, test_empty" T1
python SCRIPT list
python SCRIPT claim T1
python SCRIPT note T1 "AC1 passed, revision abc, review pending"
python SCRIPT finish T1 "AC1 passed at abc, independent review passed, retro none"
```

Add blockers first. Use release ID REASON to make a claimed task available again. Finish only after the required checks and retrospective. Script enforces transitions and dependencies. The agent verifies evidence. For changed scope create a follow-up and link its predecessor. Do not store secrets or raw transcripts.
