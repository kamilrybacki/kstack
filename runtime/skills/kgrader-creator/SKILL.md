---
name: kgrader-creator
description: Build a deterministic grader and fixtures for an observable acceptance criterion. Use for repeatable scoring logic, not subjective architecture reviews or general benchmark design.
---

Freeze the requirement, oracle, inputs, allowed normalization, evidence schema and failure semantics before implementation. Prefer an existing project assertion or trusted test runner. If the criterion cannot be decided mechanically, state what remains for a behavioral test, independent reviewer or human.

Keep expected data independent of the candidate. Treat candidate output as untrusted data. Use a parser, bounded inputs, explicit encoding and deterministic comparisons. Avoid shell evaluation, network, timestamps, accidental ordering requirements or model calls. Compare the actual outcome. For example, when validating an export, compare ID multiplicities, since count and set equality can both hide errors.

Write the smallest reusable grader with a CLI, fixtures and tests. Emit a machine-readable verdict, criterion ID, version, concise reason and evidence reference. Exit 0 for PASS and 1 for confirmed FAIL. Exit 2 for missing evidence, malformed input or grader errors (UNKNOWN). Translate UNKNOWN into missing evidence before using kverify, never feed exit 2 directly as a confirmed failing test. [Example grader](scripts/grade_ids.py) accepts two JSON arrays of nonempty string IDs and ignores ordering. Only use it where preserving multiplicity is required.

Test a known pass, deliberate defect, boundary, malformed input and a plausible false positive. Repeat identical inputs to verify stability. Compare against an independent oracle or reviewed examples. Record limitations and version. Do not promote unreliable checks into release gates. Do not modify the oracle to satisfy a candidate.
