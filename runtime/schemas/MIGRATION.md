# Legacy migration to kstack v1 contracts

`migrate_legacy.py` converts the two supported unversioned kverify files into
v1 JSON. It never guesses: anything outside the mappings below is refused with
exit code `2` and a message on stderr, with no traceback.

```text
python3 schemas/migrate_legacy.py blueprint docs/examples/kverify/blueprint.yaml --out /tmp/bp.v1.json
python3 schemas/migrate_legacy.py verification-report skills/kverify/examples/contract.json skills/kverify/examples/report.json --out /tmp/vr.v1.json
```

The migrated instance is validated with `schemas/validate.py` (`validate()`)
before it is written. Invalid output is refused, never emitted.

## Supported mappings

| Legacy file | Legacy shape | v1 output | Action |
|---|---|---|---|
| `docs/examples/kverify/blueprint.yaml` | `name`, integer `version`, `steps`, `limits` | `blueprint.v1.json` | migrate |
| `skills/kverify/examples/contract.json` + `skills/kverify/examples/report.json` | contract criteria/checks/risk/policy/author and report checks/criteria/dimensions/reviews/repairs | `verification-report.v1.json` | migrate |
| `skills/kperf/examples/budget.json` | budget thresholds | none | refuse |
| `skills/kperf/examples/measurements.json` | baseline/candidate samples | none | refuse |
| HITL approval records | human decisions | none | refuse (out of scope) |
| `kvisual-review` output | visual review | none | refuse (out of scope) |
| Any file with `schema_version` | already versioned otherwise | none | refuse |

## Explicit defaults

These values are not present in the legacy files and are filled in by the
migrator. They are stable, documented defaults, not guesses derived at runtime.

| Field | Default |
|---|---|
| `base` | `"legacy"` |
| `run.run_id` | `"legacy-<revision>"` |
| `run.step_id` | `"gate"` |
| `run.version` | `"1.0.0"` |
| `run.pending_response` | `null` |

For `blueprint`, the legacy integer `version: N` becomes `package_version` `"N.0.0"`;
a semver string passes through unchanged. `kind: "blueprint"` and
`schema_version: 1` are added.

## Lossless vs assumed fields

Carried over unchanged (lossless):

- blueprint `name`, `inputs`, `conditions`, `steps`, `limits`;
- report `revision`, `repairs`, every check (`id`, `revision`, `exit`,
  `evidence`), every criterion (`id`, `revision`, `status`, `evidence`), the six
  dimensions (`revision`, `status`, `evidence`), and every review (`provider`,
  `model`, `independent`, `revision`, `status`, `evidence`);
- contract `criteria`, `checks`, `risk`, `policy`, `author`.

Assumed or derived (documented, not lossless):

- `evidence[]` is built one entry per check from that check's evidence string,
  with id `check-<check-id>` and the evidence string as `location`. Check
  evidence strings must be non-empty; a check without one is refused.
- A missing criterion or dimension `status` becomes `UNKNOWN`; a dimension
  entirely absent from the legacy report is emitted as `UNKNOWN` with an
  explicit `missing:` evidence marker.
- `verdict` is derived: `FAIL` if any criterion/dimension/review is `FAIL` or
  any check has a nonzero exit. Otherwise return `INCOMPLETE` for unknown or
  warning status, missing exit, required ID, review or evidence, or stale data.
  Only complete successful records become `PASS`.
- Use the higher risk from the report and contract. High risk requires an
  independent reviewer with a distinct model and provider.

## Refusals

All refusals exit `2` and print `error: ...` to stderr.

- **`kperf`** â€” `kperf` budget and measurements are runtime check inputs, not
  one of the six v1 contracts. They are consumed by the `collect` tool step, so
  there is no v1 file to produce.
- **`schema_version`** â€” an already-versioned file is not legacy input;
  migrate it with the matching v1 tool or downgrade it explicitly.
- **HITL / `kvisual-review`** â€” human approval records and visual review output
  are out of scope for these two migrations.
- Missing files, unreadable files, bad JSON or YAML, and migrated instances
  that fail v1 validation are also refused with a clear message.
