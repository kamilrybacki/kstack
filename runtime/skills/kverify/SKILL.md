---
name: kverify
description: Evaluate a completed implementation against agreed acceptance criteria with execution evidence and independent cross-provider review. Use before declaring an implementation done.
---

Resolve only the capability needed now. Within permissions, follow explicit user choices, project instructions, optional kstack.json preferences, then available scoped tools and finally local defaults. Check scope and access read-only where possible. Never persist discovered availability or require setup.

Work from supplied criteria or retrieve them from the project's existing task record. No prior kplan run is required. Freeze the acceptance IDs before reviewing. Identify the exact base and candidate, including relevant uncommitted and new files. Never silently omit changes. Run relevant checks and regression tests in an authorized environment. For a repair demonstrate the same failing case on the baseline and passing on the candidate where feasible. Record command, result, revision and limitations per ID.

Reassess the actual candidate, including changes outside the original plan. Record risk, reason and effective review policy. Potential data loss, access boundary changes, irreversible migrations and project-defined high-risk changes always require cross-provider review. For ordinary changes read optional kstack.json review.cross_provider (preferred by default, required or off). If off, skip cross-provider calls for ordinary changes. Never lower a high-risk requirement because of configuration or reviewer availability.

Observe permissions, routing, cost and data restrictions first. Only use allowed delegation and providers. Require a verified different provider and a distinct model for cross-provider credit. Prefer a different model family. A different endpoint for the same model does not qualify. If unavailable, report the actual mode (same provider, self-check or pending). Required review must cover the final candidate. If missing, report incomplete unless a confirmed failure takes precedence, and keep the task open.

Give each authorized reviewer a fresh read-only context. Omit author identity, conversation, previous verdicts and solution rationale. Use identical materials and comparable budgets. Keep actual model, provider, version if known and reviewed revision in the audit record. Request:

> Given the attached one-sentence goal, requirements, exclusions, base, change and test outputs, independently try to falsify each criterion. Return ID, pass/fail/unknown, observable counterexample or supporting evidence, file and line if applicable, impact and a reproducer: a command, input or test that fails on the candidate. Without a reproducer a finding is a suggestion, not a failure. Distinguish out-of-scope ideas. Do not edit.

Include the one-sentence goal (the restated intent, never the solution rationale) so the reviewer judges against intent, not in the abstract. Review against criteria, not taste: style nitpicks and speculative generality are out of scope unless a criterion names them.

An abstract review round that reproduces nothing is wasted spend. Prefer executable evidence over another review round.

For low risk (localized, reversible) prefer one independent review. For standard changes prefer one cross-provider reviewer. For high risk require cross-provider review and seek two independent reviewers when permitted. Resolve disagreements by reproduction against the contract. A vote cannot override a failing check. A credible unresolved material risk is unknown.

## Evidence over opinion

Map each criterion to the deterministic checks that cover it in the contract `coverage` object (criterion ID to check IDs). A covered criterion needs no model review at low or standard risk. The gate derives it from the checks. A criterion that only judgment can settle stays uncovered and still needs the independent review. High risk never relaxes: it always needs cross-provider review.

A check covers a criterion only when it discriminates. Record `discriminates` on the check (`mutant_exit` nonzero, plus `evidence`) showing it fails on a known-defective revision or mutant and passes on the candidate. Use kmutation or the same repair baseline for the defective side. The gate reads `discriminates` as recorded and cannot verify it, so cite a run or artifact a reviewer can replay. A check that was never seen failing proves nothing, so the gate warns and falls back to review for that criterion.

A reviewer FAIL needs a `reproducer`. The gate treats a FAIL without one as advisory: it warns, spends no repair and earns no cross-provider credit. Ask the reviewer for a reproducer or a PASS. When the policy is required, that review still counts as missing.

Triage every reproduced finding before repairing: accepted, rejected with a counter-reproduction, or out of scope. Do not accept feedback by default, and do not reject it without a reproduction. A reproduced failure is fixed, not argued. The gate does not enforce triage. Keep it in the audit record.

When the same class of finding recurs across two tasks, hand it to kcorrect when that skill is available, so a durable guard replaces another reviewer round. Otherwise record it for the retrospective.

## Repeatable checks

For agreed budgets or performance-sensitive changes use kperf when available or equivalent project checks. Compare correct outputs on matched workloads and report before, after, spread, threshold and evidence. Merge the returned check object into report.check. Do not copy the CLI exit code into the check. A required unknown uses null exit and blocks completion. Diagnose a breach against the baseline. Without a predeclared budget label measurements exploratory. Do not waive failed correctness checks for speed.

When an approved visual prototype exists, prepare a comparison with the actual candidate at matching inputs, scenario steps and relevant viewport. Compare agreed behavior and visible outcomes. Treat styling as binding only where approved. Link evidence to each AC, flag mismatches and present them via kvisual-review or equivalent. Keep prototype selection, implementation acceptance and test results separate. A required human check remains pending without an attributable decision for this exact revision. If no access to the implementation is available, state the gap. Do not substitute a mock.

When authorized, capture a sanitized v1 evidence capsule per run under .kstack/runs/<run-id>/ or the configured evidence store. Include version, run ID, revision, environment, versions, contract, calls (empty when none recorded) and outcome per the kreplay format. Keep the SHA-256 separately in a trusted record. Exclude secrets, raw transcripts and sensitive fixtures. If recording is unavailable, state the gap. A checklist verdict needs evidence, never a subjective numeric total.

Separate cheap per-edit checks from full change verification. Before implementation identify new capabilities and existing behavior that must stay intact. Prefer existing project checks for each. Report local, CI and target-environment results independently with revision, environment and evidence. A successful local test or merge cannot verify deployment. If target acceptance is required and unverified, keep the overall outcome incomplete even if the local gate accepts. Otherwise mark target not applicable. Do not access a target without permission.

Follow the [verification blueprint](references/blueprint.md) after each implementation and repair. Run configured checks before model review. Assess all six dimensions with an evidence reference or explicit gap. Use the bundled gate for machine-readable inputs. Without a runtime or reliable inputs disclose manual evaluation and missing evidence. Never fabricate a passing report.

If implementation is authorized, allow at most two bounded repair rounds after the initial evaluation. Stop sooner on no measurable progress, missing authority or a blocker. Recheck the new revision against unchanged criteria. Keep follow-up review focused on prior findings and regressions. Track unrelated suggestions separately.

Show a compact table per ID, then overall fail if any confirmed violation, incomplete if any required evidence is missing, otherwise pass. Always label review coverage separately. Update the existing task only when authorized. If unavailable, return a pending update keyed by task ID. Without a binding return the report directly. Include a short retrospective even on failure, then close only verified work under project policy.
