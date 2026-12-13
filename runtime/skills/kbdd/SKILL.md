---
name: kbdd
description: Turn acceptance criteria, business rules or use cases into behavioral test scenarios in Gherkin or the project's existing BDD format. Use for executable specifications and acceptance test design.
---

Use the project's feature paths, language, runner and step vocabulary. Read existing steps before introducing new ones. Without a runner return a portable .feature draft. Do not add a framework or claim a scenario ran. Keep domain terms in the user's language. Use valid localized keywords with the appropriate language header or English keywords.

Map each agreed AC to at least one observable scenario. Include applicable failure, permission, boundary and retry cases. Flag missing policy instead of inventing outcomes. Preserve IDs as tags or the local equivalent. Use synthetic data, fixed clocks and independent setup. One meaningful action per scenario. Avoid implementation details, ordering dependencies and vague assertions.

Example:

```gherkin
@UC-001
Feature: Export filtered invoices

  @AC1
  Scenario: Include matching invoices beyond page one
    Given 37 matching invoices and 5 nonmatching invoices
    And the page size is 20
    When I export all matching invoices
    Then the CSV contains exactly the 37 matching invoice IDs once each
```

Use Scenario Outline with Examples for genuine input variations. Check that placeholder names match columns and that every row has expected results. Report uncovered ACs and scenarios without a requirement. Run an available authorized parser or dry run to detect invalid syntax, undefined or ambiguous steps. Report syntax, step binding and actual execution separately. A passing parser cannot establish business correctness.
