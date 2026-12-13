---
name: kperf
description: Profile latency, throughput, memory, CPU, UI responsiveness or tool-call regressions. Use in QA for performance-sensitive changes, slow workflows or explicit performance budgets. For comparing answer quality across models use kbenchmark.
---

Use the user's language. Start from the affected user action, reproduction and workload. Inspect project budgets, existing CI measurements and authorized observability before adding instrumentation. Use [platform guidance](references/platforms.md) only for the relevant stack. For a low-risk change with no plausible performance impact record why this check is not applicable.

1. Before comparing, freeze the scenario, expected correct output, base revision, metric definition, units, direction, required sample count, allowed variability and budget. Use existing acceptance criteria or a user-approved limit. With no budget, report exploratory evidence only. Never set a release threshold after seeing results.
2. Run the same workload on base and candidate in a matched environment. Record tool versions, build flags, data size, concurrency, device, power state, cache and warmup. Separate cold and steady-state runs. Interleave variants and repeat independently. Verify output and error rate first. Never stress production or incur paid compute without explicit authority.
3. Isolate bottlenecks using traces, profiles and controlled experiments. Separate measurements from hypotheses. Change one variable at a time when authorized. Preserve correctness and rerun the original scenario without profiler overhead. A profile identifies suspects. A comparable benchmark tests the effect.
4. Report scenario, revisions, metric, before and after, absolute and relative change, variability, budget, outcome and evidence links. Include tradeoffs and uncertainties. A failed absolute budget already present on base is still a failure. Label whether the change introduced it. Do not equate unrelated environments, estimated metrics or faster incorrect output with improvement.
5. For a required check use [the budget protocol](references/budget.md). Reserve its ID in kverify before the run. Provide the structured check, including null exit on missing evidence. Do not let a performance pass substitute for any functional check. Use kbenchmark to compare skill or harness variants and kretro for recurring, verified bottlenecks.

Keep profiles local and sanitized. Record references rather than raw traces, query payloads, user identifiers or tokens. Do not install profilers, change production settings or upload traces without authority.
