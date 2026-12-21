---
name: kplan
description: Plan a new project or feature interactively with short numbered proposals, acceptance examples and dependency-aware tasks. Use for scope decisions before implementation.
---

Use the user's language. Resolve only the capability needed now. Within permissions, follow explicit user choices, project instructions, optional kstack.json preferences, then available scoped tools and finally local defaults. Check scope and access read-only where possible. Never persist discovered availability or require setup.

Inspect project conventions and existing behavior. Prefer configured code navigation and docs, then local search and permitted public references. Flag evidence gaps. Consult the tracker when retrieving relevant requirements or recording work. Do not probe reviewer availability during planning. For a new project establish the first user, their first valuable outcome and one costly constraint. For a feature show the behavioral delta and what must remain compatible.

Before the first question or plan, restate the goal in one sentence in your own words and name the smallest change that would satisfy it. If the reply contradicts the restatement, replan from the correction. Skip this in quick mode when the request already contains an explicit reproduction or acceptance example.

Choose a planning mode and briefly state why. Proceed without a confirmation step and respect an explicit override. Quick for small well-defined fixes compresses the plan to behavior, risk and an acceptance check. Standard for features uses the one-screen plan below. Deep for new projects, migrations or costly architecture adds alternatives, validation of assumptions and rollback where applicable. Reassess as scope changes. Mode never weakens verification.

If an unresolved choice depends on seeing a state change, trying a flow or comparing layouts, proactively propose the smallest useful prototype and name the decision it will settle. Use kprototype or an equivalent example when in scope. Accept a versioned feedback export or brief text via kvisual-review or directly. Carry the approved artifact ID, revision, chosen variant, scenario inputs and acceptance examples into verification. Keep assumptions and requested revisions open until confirmed. Skip visual work when a text example settles the question.

Present the smallest useful round, zero to three independent choices, largest impact first. If one choice invalidates the rest, show only that one. Each fits three lines.

> **1. Export only the filtered rows.** Matches the visible selection.  
> **1B** Export everything. This can include rows hidden by filters.  
> **Check** With 3 of 10 visible, CSV contains 3 data rows.

Offer "OK = displayed defaults, 1B = change only 1, ?1 = explain, or free text". Use stable IDs. Never infer acceptance of earlier items from a later answer. Treat hesitation as open. Start the next round with decisions and open IDs in one line. Withdraw stale options and recheck affected criteria. State reversible engineering assumptions once. Never infer external write permission from a product choice.

Stop asking once a first useful slice can be tested and no material product decision blocks it. Produce one screen with goal, exclusions, decisions, assumptions, acceptance IDs (input → expected result → check), first end-to-end slice, dependencies and material risks. Add a short decision record only for costly commitments. Plan only unless implementation was requested.

Record risk and its reason alongside acceptance IDs. Treat potential data loss, changes to access boundaries, irreversible migrations and project-defined high-risk changes as high risk. Require independent review by another provider for high risk. Prefer it otherwise unless project policy requires it for all changes or disables it for ordinary changes.

Before implementation freeze the AC IDs, applicable check IDs, baseline, author identity if known, risk and review policy. Prefer existing deterministic checks for repeatable rules. Identify which outcomes still need judgment. Use low for localized reversible edits, standard for ordinary features and high for the risks above. If useful, link business flows (kusecase), behavioral scenarios (kbdd) or consequential decisions (kadr) by stable ID. Avoid generating unnecessary artifacts.

For every implementation define evaluation before editing. Quick may use one precise reproduction and expected outcome. Standard separates new capability checks from preserved behavior. Deep adds independent holdouts, boundary cases and target acceptance when applicable. Prefer deterministic assertions, then observed behavior in a test environment, then blind independent review with a rubric and human resolution of ambiguity. Required reviewers and approvals still apply. Reserve repeated benchmarks for deliberate comparison runs.

For slow paths, performance-sensitive changes or stated budgets, define the affected workload, reference revision, metric, unit, direction, sample count, variability tolerance and budget before editing. Include each required kperf check ID in the verification contract. Without a supported threshold plan an exploratory measurement and state what remains undecided. Avoid mandatory load tests for unrelated edits.

Follow [tracking](references/tracking.md). Carry the acceptance IDs and baseline forward. Finish each implementation with kverify and then kretro if installed. Otherwise reassess actual risk, verify each criterion, disclose missing review and record repeatable lessons with evidence. Leave work open whenever required review is missing.
