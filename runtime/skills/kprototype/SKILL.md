---
name: kprototype
description: Build a disposable interactive prototype to settle one product question with a human, especially a business rule, state transition or competing UI layouts. Use before implementation when a concrete example will resolve uncertainty.
---

Start with one decision ID, the affected actor and the observable behavior that separates the alternatives. Reuse an existing use case or criteria. State which inputs are synthetic, which constraints are real and what the prototype omits. If a single written example settles it, use that instead.

Choose the least expensive artifact that exposes the uncertainty. See the [nine artifact types](references/artifacts.md) for additional options. Default to one self-contained offline HTML file with inline CSS, JS and SVG as needed. Prefer the actual project frontend when evaluating real component behavior.

- Business behavior: one offline HTML file with a pure transition function, visible state, guided scenarios and free exploration. Show relevant time, ownership and quantities. Use an explicit simulated clock. Reset to the same seed. Include a normal path, a collision or edge case and a recovery path.
- Interface layout: two structurally different approaches using the same data and viewport. Reuse the product's actual components where feasible. Show empty and error states when relevant.
- Configuration: live controls, a preview, a reset and an exportable summary of the chosen values with units.
- Architecture: an annotated flow with a failure trace and concrete tradeoffs. Avoid a full application for a diagram.

Use existing design language and the reviewer's vocabulary. Where the project has none, choose a look on purpose and leave out stock model styling (cream background, italic accent words in headlines, 01/02/03 section labels, monospace labels, pill buttons), so the reviewer judges the behavior and not a template. Keep controls keyboard-operable and make state changes readable without color. Avoid external services, credentials, production data and writes. Keep the prototype separate from release code. Give each revision a fresh identifier. When possible provide a local HTML artifact requiring no server.

Verify the distinguishing case on both alternatives, reset, invalid transitions, mobile width and keyboard navigation. Display the question and suggested first action. Before handoff, specify the scope of the decision and a way to reply in text. Pass variant IDs, version and scenario IDs to kvisual-review when available. Keep the resulting decision and examples as evidence. Never promote prototype code automatically.
