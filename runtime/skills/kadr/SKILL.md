---
name: kadr
description: Draft or maintain an architecture decision record (ADR) for a consequential technical choice, its alternatives, tradeoffs and reversal conditions.
---

Use the repository's ADR location, template, language, numbering and status vocabulary. Search for earlier decisions on the topic, including superseded ones. If the decision already exists, link it or prepare a successor. Avoid ADRs for routine implementation details.

Without a convention, use docs/adr/NNNN-short-title.md with the next free number. Check for collisions before writing. Default to Proposed. Record Accepted only on explicit supporting evidence. If asked only for text, return a draft.

## Record format

1. **ADR-NNNN · decision title** with status, date and known decision makers.
2. **Context** with linked UC, AC or task, constraints, measurable drivers and assumptions.
3. **Options** including the status quo where feasible. Compare each against the same drivers and state what remains uncertain.
4. **Decision** with one clear choice, its scope and why it wins. Label recommendations as proposals.
5. **Consequences** including costs, operational dependencies, risks, reversibility and the evidence or threshold for revisiting.
6. **Links** to earlier decisions, implementation, checks and successor if applicable.

Verify IDs, links and factual claims against available evidence. Mark unknowns explicitly. Preserve historical rationale. When a replacement is accepted, link both records and update only the old status and successor metadata with write authority. Never silently rewrite an accepted decision.
