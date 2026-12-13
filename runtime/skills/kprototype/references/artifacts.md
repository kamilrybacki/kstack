# Choose by decision

| Type | Decision | Minimum useful artifact |
|---|---|---|
| simulation | Which business rule handles this edge case? | Visible state, same event sequence, recovery and reset |
| playground | Which parameter value is acceptable? | Live preview, units, bounds, reset and chosen values |
| comparison | Which approach works better? | Matched input, two alternatives, tradeoffs and a way to reject both |
| wireframe | Where should a user start or recover? | Clickable path through relevant screens with realistic labels |
| architecture | Where should responsibility sit? | Boundaries, data direction and one failure path |
| timeline | When did the process diverge? | Ordered events with status before and after each relevant step |
| visual-diff | Was the change intentional? | Matched baseline and candidate with stable state and viewport |
| eval-viewer | Which output meets the rubric? | Anonymous outputs, per-case evidence, tie and insufficient-evidence options |
| decision-tree | Which exception wins? | Branch predicates, reachable outcomes and a boundary example |

Pick one primary type. Add a second view only if it resolves a separate uncertainty. These are authoring patterns, not installed renderers. Mark mock data and unsupported interactions, preserve revision and scenario IDs, and offer both a short text response and local JSON export for interactive decisions.
