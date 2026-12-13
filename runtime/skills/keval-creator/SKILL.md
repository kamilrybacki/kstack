---
name: keval-creator
description: Design repeatable agent, skill and blueprint evaluations before implementation. Define capability, regression, activation and negative cases, graders and trial metrics. Use for evaluation suites, not a single change verdict.
---

Start from the user outcome and a real baseline. Freeze case IDs, expected effects, forbidden side effects, environment, trial count, budget and grading logic before examining candidate output. Keep held-out answers outside the agent's prompt. Exclude secrets and production writes.

Write evals/evals.json with skill_name and an evals list. Each case has a unique id, prompt, expected_output, kind (capability or regression), grader (code, model or human) and any required fixtures. For existing suites retain their IDs and document missing classifications. Include a normal case, an edge or failure case, a previously working behavior and a near miss where the skill stays inactive. Keep selection and explicitly loaded behavior in separate suites.

Prefer output or state assertions in code. For judgment give a blind reviewer anchored criteria, an example of a disqualifying error and the same evidence for each variant. Calibrate on known good and bad results. Escalate ambiguity to human review. Keep unstable graders out of blocking checks. Grade observable outcomes, never reward a particular tool sequence unless required.

Run baseline and candidate separately on the same fixtures, budgets and versions. Use fresh independent trials with no shared repair history. Count the initial implementation plus its repairs as one trial. Replay tool responses from sanitized fixtures when available. Stop on missing fixtures. Never turn a replay into a live write. Require approved isolation before running untrusted generated code.

Use [the trial format](references/trials.md) and scripts/metrics.py for fixed batches. Report pass@1, pass@k, pass^k, sample size, false triggers, cost and duration when available. Keep failed and unobserved results distinct. Group by version and kind. Choose thresholds from project risk before running. Never promote solely from a small perfect sample.

Report local, CI and target-environment acceptance separately. If deployment is outside scope mark target not applicable. If required but unavailable mark it unverified. Keep evidence IDs and version information in the run record. Do not publish or activate anything.
