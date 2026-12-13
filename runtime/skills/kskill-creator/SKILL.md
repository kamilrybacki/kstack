---
name: kskill-creator
description: Create or revise a portable kstack Agent Skill from an agreed procedure, including activation boundaries, examples and optional scripts. Use for skill authoring, not installation or publication.
---

Start from one real request, a nearby request that should not trigger, and an observable outcome. Read existing skills, drafts and project memory for overlap. Choose one action and give a reason: reuse unchanged, revise, create or defer. Prefer a reference or script inside an existing skill if the trigger is the same. Apply the project's learning policy to automatic retrospectives. A user-requested draft can be written directly.

Use the project's source path for requested authoring. Stage automatic revisions outside active discovery. Match directory and YAML name. Use lowercase letters, digits and internal hyphens, at most 64 characters. Write a short description with concrete triggers and exclusions. In SKILL.md specify prerequisites, bounded actions, outcome, verification and stop conditions. Use the user's language in responses. Keep optional detail in linked references. Redact examples. Avoid mandatory host-specific tools and private absolute paths.

For repeatable mechanics add a tested local script with explicit inputs, outputs and failure codes. Optional kblueprint-creator can describe mixed script/tool/agent/human flows. Keep the Markdown procedure usable without a runner. If the skill is bundled, include its local resources, declare external prerequisites and keep version metadata outside the content digest calculation when self-referential.

Use keval-creator when available or write evals/evals.json containing skill_name and evals with unique id, prompt and expected_output. Include a target case, a regression or holdout, and a near miss. Keep answers outside the instructions. Check name, paths, links and scripts in a clean copy. Test selection separately from prompted use. For untrusted candidate code require an approved isolated environment. Without one report pending.

Report the chosen action, files, evidence and gaps. Activation requires positive evaluation, independent review and user approval of that exact version. Do not publish, install or overwrite an active skill merely because a draft was requested.
