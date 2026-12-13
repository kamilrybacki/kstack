# kstack runtime contracts · v1

Versioned JSON Schemas for the optional kstack runtime (MVP-1, epic `task-iun`,
task `task-dya`). The schemas are the contract; executable code is later work.

## Files

| Contract | Schema | Valid fixture | Invalid fixture |
|---|---|---|---|
| skill manifest | `skill-manifest.v1.schema.json` | `fixtures/skill-manifest.valid.json` | `fixtures/skill-manifest.invalid.json` |
| blueprint | `blueprint.v1.schema.json` | `fixtures/blueprint.valid.json` | `fixtures/blueprint.invalid.json` |
| lock file | `kstack-lock.v1.schema.json` | `fixtures/kstack-lock.valid.json` | `fixtures/kstack-lock.invalid.json` |
| evaluation | `evaluation.v1.schema.json` | `fixtures/evaluation.valid.json` | `fixtures/evaluation.invalid.json` |
| verification report | `verification-report.v1.schema.json` | `fixtures/verification-report.valid.json` | `fixtures/verification-report.invalid.json` |
| evidence capsule | `capsule.v1.schema.json` | `fixtures/capsule.valid.json` | `fixtures/capsule.invalid.json` |

A coherent end-to-end kverify bundle lives in `examples/kverify/`.

## Conventions

- JSON Schema **draft 2020-12** (`"$schema": "https://json-schema.org/draft/2020-12/schema"`).
- File name is `<kind>.v1.schema.json`; `$id` is `https://kstack.dev/schemas/<kind>.v1.schema.json`.
- Every instance is an object with:
  - `kind` — `const` equal to the contract kind (prevents validating one contract as another);
  - `schema_version` — `const` `1` (a different version is a hard validation error).
- `additionalProperties: false` at the top level. Unknown fields are rejected so a
  newer producer cannot silently smuggle state past a v1 consumer.
- `package_version` / `version` fields are semantic versions: `^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$`.
- Digests and file hashes are lowercase hex SHA-256: `^[a-f0-9]{64}$`.
- File paths are relative, use `/`, and must not escape the package:
  `^(?!/)(?!.*(?:^|/)\.\.(?:/|$)).+$`.
- Fixture name suffix `.valid.json` must validate; `.invalid.json` must fail.

## Resume state

The runtime must be able to stop between steps and resume without repeating an
accepted step or resetting the repair budget. That state is carried by the
`run` object, which is **required** in `verification-report.v1.schema.json`:

```json
"run": {
  "run_id": "run-2026-12-12-demo",
  "step_id": "gate",
  "version": "1.0.0",
  "repairs": 0,
  "pending_response": null
}
```

- `run_id` — stable identifier of the run (kverify blueprint step IDs are reused across runs).
- `step_id` — the step control is at or handed off from.
- `version` — the evaluated package/change version, so a stale answer is rejected.
- `repairs` — repair counter; bounded to `0..2` (the kverify repair budget is never reset by a restart).
- `pending_response` — `null`, or an object `{step_id, version, kind, since}` describing
  an answer the runtime is waiting for. A response is only accepted for the same
  `step_id` and `version`; a review of a previous revision does not close a new one.
  Replaying a capsule never invokes tools: `capsule` requires
  `"replay": {"execute_tools": false}`.

## Blueprint limits

`limits` is required and bounded so a malformed blueprint cannot exceed the budget:

- `max_repairs` — integer `0..2`.
- `stop_on_no_progress` — boolean.
- `timeout_seconds` — optional integer `1..86400`.
- `steps` — `1..100` items, each `type` is one of `script`, `tool`, `agent`, `human`.
  Unknown step kinds fail validation (the step is a `oneOf` over the four kinds).

## Validation

Run with the locked uv environment for JSON Schema 2020-12, URI and date-time
format checks. The CLI additionally checks ID uniqueness, pending step/version
and PASS consistency. A schema alone does not establish evidence or file integrity.

```text
uv sync --frozen
uv run --offline --frozen python schemas/validate.py <kind> <instance.json>
uv run --offline --frozen python -m pytest tests/test_schemas.py -q
uv run --offline --frozen python -m pytest tests/ -q
```

`validate.py` exits `0` for a valid instance and `2` for invalid input, a missing
schema, or unreadable JSON.

## Legacy formats

Existing, unversioned files (`skills/kverify/examples/{contract,report}.json`,
`docs/examples/kverify/blueprint.yaml`, `skills/kperf/examples/*.json`) predate v1.
`MIGRATION.md` and `migrate_legacy.py` define the migration and its assumptions;
anything outside that mapping is explicitly refused rather than guessed.
