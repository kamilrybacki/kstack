---
name: kpr
description: Draft or update a standardized pull request or merge request title and body from a real change, its task and verification evidence. Works with GitHub PRs and GitLab MRs.
---

Use the user's language or repository convention. Resolve the target branch and repository from explicit context or project settings. Inspect the complete base-to-head change and relevant commits. Separate any uncommitted or unpushed work from the proposed remote changes. Without a reliable diff, return a provisional outline with missing inputs. Never invent issue IDs, checks or URLs.

Prefer the project's PR/MR template and title rules. Preserve user-written sections when updating. Otherwise use this structure, omitting irrelevant optional sections:

- **Title** Imperative summary of the observable change. Use a scope prefix only by convention.
- **Why** User problem, linked task or UC and scope boundary.
- **What changed** Behavior before and after, compatibility and relevant ADRs.
- **Verification** Table of AC ID, scenario or command, result, evidence and revision. Separate local checks, CI and independent review. Carry over kverify warnings, failures and missing evidence.
- **Rollout** Risk, migration order, rollback or recovery for material changes.
- **Reviewer focus** Unresolved decisions or manual checks.

Check that each claimed change is in the diff and every required AC is accounted for. Label unrun checks explicitly. Never mark ready on a missing required gate or reuse a report for another revision. Use references instead of issue-closing keywords unless requested. Exclude secrets, private logs and irrelevant history.

Return title and body by default. Only create or update remotely with explicit authorization, using the project's configured tool. Search for an existing request on the same source and target first. Prefer draft on creation, verify the resulting URL and revision. Publishing does not authorize merging.
