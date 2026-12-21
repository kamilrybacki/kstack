---
name: kno-prose
description: "Audit instruction prose (AGENTS.md, CLAUDE.md, rules, skills): turn what can be enforced into checks, delete prose only after proof or a blinded ablation. Use for audyt instrukcji, no prose or shrink the rules."
---

Method adapted from the public pstack `/no-prose` idea (no code reused). Unstructured text is a liability: every sentence either has an enforcer, restates code, or has to earn its place.

1. **Inventory.** List the instruction files and every claim, one line each, with id, file:line and class: `restates-code`, `enforceable`, `judgment`, `operational` or `security`. A code comment that restates the code is a claim too.
2. **Enforce first.** For each enforceable claim follow kcorrect: a lint whose error names the replacement, a type or a test, shown failing on a real violation. Only then delete the prose. Never delete an operational or security claim unless code enforces it. Move procedures that apply to one task into a skill loaded on demand and shrink the root files.
3. **Ablate what survives.** For judgment prose write the rubric and the prune rule first (margin and replicate count). Use one or two real tasks, at least 3 fresh sessions per condition (with and without the claim) under matched budgets, and a separate judge that sees only anonymised outputs. Prune a claim only if the without-mean is not below the with-mean by more than the margin. Paid backends need approval. Respect the review policy for the judge's vendor.
4. **Record a ledger** and check it: `python scripts/check_ledger.py ledger.json [--root DIR]` from the skill folder. Exit 0 means consistent, 1 means a rule is broken (read `errors`), 2 means unreadable or incomplete input. It proves the bookkeeping (classes, enforcer proofs, the prune rule applied to the recorded scores), not that the judge was right.

Ledger fields: `files` (path, bytes_before, bytes_after), `claims` (id, where, class, decision `keep|delete|enforce|ablate`, optional `enforcer` with path and proof) and `ablation` (prune_rule, margin, replicates, judge `blinded`, results with claim, condition `with|without` and numeric scores).

Report counts per class, the proposed diff and the ledger. Make no edits to shared instruction files without approval. Stop when every claim has a decision.

Use the current role's approved capabilities. In Splicedock sessions resolve tools and supporting skills from the active profile only. Report a missing prerequisite instead of searching repositories or installing substitutes. Keep the requested output format and language.
