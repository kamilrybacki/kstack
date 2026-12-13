---
name: kblueprint-creator
description: Design or revise a kstack blueprint.yaml for a bounded workflow mixing deterministic checks, tools, agent judgment and human decisions. Validate the draft without executing it.
---

Read the actual skill and identify its trigger, inputs, success evidence, exceptions and stop conditions. If a single command suffices, prefer documenting that command. Keep a plain Markdown path for hosts without runtime support.

Draft blueprint.yaml beside SKILL.md using this provisional v1 format:

```yaml
name: example-check
version: 1
steps:
  - id: collect
    type: tool
    capability: checks.read
  - id: assess
    type: agent
    capability: review.independent
  - id: decide
    type: script
    run: scripts/gate.py
    inputs: [contract, report, revision]
  - id: confirm
    type: human
    when: 'decide.action == "ACCEPT" and project.requires_approval'
limits:
  max_repairs: 2
  stop_on_no_progress: true
```

Name matches the skill. Version is the blueprint format, distinct from bundle semver. Use ordered, unique step IDs. Pick script for deterministic work, tool for a scoped capability supplied by the host, agent for judgment and human for a material decision. Only script uses run, a relative file inside the skill. Never embed shell fragments or secrets. Use inputs for symbolic data names. Conditions remain descriptive, never evaluate them as code.

Document who supplies each input and validates each result. For missing mandatory capabilities stop with a blocker. A skipped step cannot count as success. Bind handoffs to run, step, revision and remaining budget. Do not automatically retry uncertain writes. Test a successful trace, missing evidence, stale reply and exhausted budget on paper.

Validate with `python scripts/validate.py PATH_TO_SKILL/blueprint.yaml` from this creator's directory (Python 3.10+ and PyYAML). For a separate example pass `--root PATH_TO_SKILL`. This checks draft structure and paths only. Report unevaluated conditions and untested execution explicitly.
