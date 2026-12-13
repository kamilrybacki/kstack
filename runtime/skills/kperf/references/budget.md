# One required metric per check

Run from the skill folder, using Python 3.10+ and the standard library:

```text
python scripts/budget.py examples/budget.json examples/measurements.json demo-r2
```

The example is synthetic. Freeze the budget separately from observations. The last argument is the actual candidate revision from the host. Include the budget's check ID in kverify contract.checks. Merge the returned check object into report.check, never map the process return code directly. Missing evidence maps to null in the check. A malformed budget yields no usable check and must leave the required ID missing.

Both variants must have the same number of independent observations. Use one nonnegative number per run in the declared unit. Pin the workload and environment using immutable IDs or digests. The caller verifies real provenance and functional equivalence. The calculator compares labels and numbers only.

The center is the median. Spread is 100 × (maximum − minimum) / median for each batch. This conservative noise check is sensitive to outliers. With a zero median only an all-zero batch has a defined spread. The regression percentage is positive when worse, using the baseline median and the configured direction. A zero baseline needs an absolute-only budget. Relative and absolute checks both apply when configured. Equality with a threshold passes. Use project-specific thresholds, not the example values.

- 0 PASS when within budget.
- 1 FAIL for a confirmed breach. Inspect baseline_breach to distinguish an existing absolute violation.
- 2 UNKNOWN for missing, noisy, stale, malformed or incomparable data. A required unknown blocks acceptance.

Example input files: [budget](../examples/budget.json) and [observations](../examples/measurements.json).
