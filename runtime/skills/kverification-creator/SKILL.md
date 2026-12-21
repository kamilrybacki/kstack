---
name: kverification-creator
description: "Create or maintain a per-application verification skill that launches the real app and drives it to confirm a change works. Use for skill weryfikacji aplikacji or verification skill. Not for unit tests (ktest) or acceptance review of one change (kverify)."
---

Method adapted from the public pstack `create-verification-skill` idea (no code reused). One app gets one verification skill, so later changes are checked in the running product instead of by reading code.

1. **Discover.** Find how the app is launched and driven: an existing project run skill, README, scripts, compose files. Reuse what exists. Report what is missing instead of inventing it.
2. **Draft the skill** with: launch command and readiness probe, fixtures and environment (never production, no secrets in the skill), how to drive it (CLI call, HTTP request, browser or TUI through the profile's tools), the observable pass and fail oracles, teardown, known flaky points, and cost or side-effect limits.
3. **Prove it.** Run the draft once against a known-good revision (must pass) and once against a revision or mutation with a known defect (must fail). Keep the failing run as the counterexample. If it cannot tell them apart it verifies nothing.
4. **Place it** as a candidate at `.kstack/candidates/<app>-verify/<version>/SKILL.md` with evals and a provenance note. Do not activate or install it without approval for that exact version.
5. **Maintain.** When a verification run fails for a non-product reason (stale launch step, moved port, changed fixture), fix the skill in the same change and re-run both proofs.

Success: both proofs recorded and a reviewer can run the skill from a clean checkout. Stop when the app cannot be launched in a safe environment and report the blocker.

Use the current role's approved capabilities. In Splicedock sessions resolve tools and supporting skills from the active profile only. Report a missing prerequisite instead of searching repositories or installing substitutes. Keep the requested output format and language.
