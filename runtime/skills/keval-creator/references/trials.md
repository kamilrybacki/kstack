# Fixed-batch metrics

Use one file per version, task family, environment and invocation mode. Freeze the expected case IDs in a separate suite before trials. For k=3:

```json
{"evals":[{"id":"export","kind":"capability"},{"id":"empty","kind":"regression"}]}
```

The example shows the fields read by the scorer. Keep prompts and expected outcomes in the full evaluation suite. Results are ordered by trial number:

```json
{"export":["FAIL","PASS","PASS"],"empty":["PASS","PASS","PASS"]}
```

Run `python scripts/metrics.py suite.json results.json --k 3` from the creator directory. This example has capability rates 0/1, 1/1, 0/1 and regression rates 1/1, 1/1, 1/1 respectively.

Each case contributes once. pass@1 counts first-trial successes. pass@k counts cases with at least one success. pass^k counts cases with all trials successful. These are observed rates for exactly k trials per case. They are not estimates from arbitrary larger pools. Missing, extra or unknown results invalidate the batch. Exit 0 means the calculation completed, not that quality passed. Exit 2 means invalid inputs. Use independent trial records to verify provenance before aggregating.
