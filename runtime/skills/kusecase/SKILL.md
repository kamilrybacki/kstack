---
name: kusecase
description: Write business requirements and user-facing use cases with business rules, alternate flows and measurable acceptance criteria. Use for domain documentation before design or for documenting existing behavior.
---

Read domain terminology, existing documentation and any agreed plan. Use the audience's language. Distinguish current behavior, requested behavior, assumptions and unresolved policy. Ask only about a business decision that changes the outcome. Do not infer a business rule from an implementation accident.

Use the project template and existing stable identifiers. Otherwise draft a Markdown record under docs/use-cases/ when writes are requested. For a business overview group related use cases by goal and define shared rules once.

## UC-001 · Actor achieves outcome

- **Outcome** Who benefits, why, observable success measure if known, exclusions.
- **Actors and trigger** Primary actor, other parties, permissions, initiating event.
- **Preconditions** State and data required before the trigger.
- **Main flow** Numbered actor actions and observable system responses.
- **Alternatives and failures** Reference the branching step. State recovery, final state and any side effects that must not occur.
- **Rules** Stable BR IDs, authoritative source, exceptions and open questions.
- **Postconditions** Success guarantees and guarantees even on failure.
- **Acceptance** Table of stable AC ID, related flow or BR, initial state, action and expected observable result. Link existing scenarios and decisions.

Check that each material flow has a criterion or explicit open question. Preserve IDs across edits. Avoid duplicate definitions, invented metrics and technical design choices. Keep examples synthetic. Offer the AC mapping directly to behavioral tests without requiring another skill.
