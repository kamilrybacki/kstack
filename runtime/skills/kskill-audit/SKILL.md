---
name: kskill-audit
description: Audit a skill collection for overlapping triggers, stale instructions, missing dependencies and behavioral regressions. Use for periodic library review or comparison with an earlier revision.
---

Work read-only by default. Identify the catalog, baseline version, supported hosts and available evidence. Start with names and descriptions. Use scripts/inventory.py DIRECTORY on a local collection of direct child skill folders (Python 3.10+ and PyYAML). It checks basic metadata and local Markdown file links. Inspect remote manifests through authorized readers only.

For each possible overlap, compare actual trigger, expected output, permissions and exclusions. Test one matching request for each skill and one ambiguous near miss. A shared noun is insufficient evidence of duplication. Separate complementary jobs such as designing an evaluation and running a benchmark. Inspect bodies only where needed.

Check commands, paths and tool names against current project files and approved documentation. Distinguish stale instructions from optional tools unavailable on this host. Confirm regressions by comparing the same case on baseline and candidate with matched fixtures. Report unverified if either side lacks evidence. Structural success cannot establish behavioral quality.

Return a prioritized list with affected skills, evidence location, user impact, confidence, suggested action (keep, clarify, merge, revise, archive) and a regression check. Identify callers, migration steps and rollback before recommending removal. Never delete or deactivate automatically. Keep raw prompts and private tool outputs out of shared reports.
