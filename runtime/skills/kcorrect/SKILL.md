---
name: kcorrect
description: "Fix a repeated mistake class at the highest level that prevents it (architecture, types, lint, test, docs last) instead of adding another instruction. Use for popraw klasę błędów, powtarza się ten błąd or the same mistake class keeps coming back."
---

Method adapted from the public pstack `/correct` idea (no code reused). The instruction is the symptom: a rule that has to be repeated needs an enforcer.

1. **Qualify.** A mistake class counts after two independent occurrences (distinct tasks, retries of one incident count once) or one occurrence with serious impact and concrete evidence. Otherwise record a redacted observation and stop.
2. **Name the class** by the invariant that was broken, not by the incident. Attach the real instances (commit, diff or run id).
3. **Pick the highest level that works**, in this order: architecture (remove the hazard or make the wrong state unrepresentable), types, a lint or static check whose error message names the correct replacement, a test, and only then documentation. Give one line per rejected higher level.
4. **Prove the enforcer.** It must fail on a real past instance and pass on the corrected one, and abstain on a named boundary case. A check that cannot be shown to fail is not an enforcer. Never weaken or delete an existing check to make a new one pass.
5. **Record the rule and its enforcer** as one row (rule, enforcer path, proof instance) in the project's instruction file. A rule without an enforcer is marked unenforced. When an unenforced rule is broken again it is a repeat: escalate one level in the same change instead of restating it louder.
6. **Scope.** Edit only the assigned project. Operational and security rules stay in place until code enforces them. Shared configuration and activation need approval.

Success: a failing-then-passing proof exists and the table row points at it. Stop when no level above documentation is feasible and say why. Use kretro to decide what is worth remembering and kno-prose to prune the prose this replaces.

Use the current role's approved capabilities. In Splicedock sessions resolve tools and supporting skills from the active profile only. Report a missing prerequisite instead of searching repositories or installing substitutes. Keep the requested output format and language.
