# Local evidence capsule v1

One JSON document per run, e.g. .kstack/runs/R1/capsule.json. Use synthetic or redacted data only. Retain the SHA-256 printed by seal in a separate trusted record, e.g. the project's existing task or protected CI artifact. A hash kept beside mutable data alone cannot prove authenticity.

```json
{
  "version": 1,
  "run": "R1",
  "revision": "demo-r1",
  "environment": "fixture",
  "versions": {"skill":"1.0.0","harness":"demo","model":"fixture"},
  "contract": {"AC1":"two records"},
  "calls": [{"request":{"tool":"rows.list","args":{}},"response":["A","B"]}],
  "outcome": {"AC1":"PASS"}
}
```

From the skill folder run the following after replacing the example paths and digest:

```text
python scripts/capsule.py seal capsule.json
python scripts/capsule.py replay capsule.json TRUSTED_SHA256 requests.json
```

The requests file for this example is `[{"tool":"rows.list","args":{}}]`. Matching ignores JSON object key order, preserves array order and distinguishes true from 1. Replay validates the entire sequence before emitting responses. Empty call lists are allowed for local-only work. Output can contain sensitive data, so keep it in the authorized environment.

Seal validates structure and hashes the exact file bytes without altering them. Store a new record after any edit. Exit 2 means invalid input, digest mismatch or divergent requests. This offline reader makes no live calls, performs no automatic redaction and cannot authenticate the original producer.
