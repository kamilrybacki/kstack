---
name: kbenchmark
description: Compare model, skill or harness variants on matched independent trials. Use for a benchmark or release comparison, not for grading one implementation or designing a new suite.
---

Identify one variable, baseline and candidate versions, intended users and the decision the comparison supports. If multiple things changed, label the comparison as a system comparison. Do not attribute a difference to a single component.

Use kperf or equivalent project checks for individual performance budgets. Keep quality trial counts and timings separate. Include failed tasks when reporting total time and cost per solved task. Track tool calls, retries, time to first useful action and completion time when available. Compare replay and live runs separately.

1. Before seeing outcomes, freeze case IDs, capability/regression labels, critical invariants, graders, fixture digests, environment, trial count k, time and cost budgets, and minimum worthwhile benefit. Separate implicit activation from explicit use. Prefer existing approved results. Do not start paid runs or transmit restricted data without authorization.
2. Run matched cases in isolated fresh sessions, rotate order, blind reviewers to the variant, and use the same tools and limits. Retain one sanitized evidence record per trial. Repairs within a session count as part of that trial. Exclude duplicated run IDs and rerun missing pairs before drawing conclusions. A replay is not a new independent trial.
3. For each kind and version count cases that pass the first attempt, any of k attempts, and all k attempts. Divide each by the number of cases. If available, use keval-creator/scripts/metrics.py on each complete batch. Never replace missing results with a pass or discard hard cases. Report incomplete batches separately.
4. Compare paired changes by case ID, including new failures, existing baseline failures and recovered cases. Verify suspected pre-existing failures on the unchanged base with the same configuration. A known failure may still block release. Report false activations, measured elapsed time and actual cost when available. Use unknown for missing measurements.
5. Present a table with denominators, version IDs, pass@1, pass@k, pass^k, duration, cost and evidence. Recommend retain, investigate or promote for review against the frozen criteria. Highlight critical regressions even if averages improve. Do not auto-activate or claim statistical confidence from a small sample.

Run `python scripts/compare.py suite.json baseline.json candidate.json --k 3` from the skill folder. Suite example: `{"evals":[{"id":"AC1","kind":"regression"}]}`. Each batch maps the same IDs to ordered results, e.g. `{"AC1":["PASS","FAIL","PASS"]}`. Output reports counts, denominator and changed case IDs for each metric. Exit 0 means comparable data, not a passing candidate. Exit 2 means invalid input. Check version, independence, cost and duration separately in trial records.
