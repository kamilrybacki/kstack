---
name: kstack
description: Route a new kstack case, select skills and tools from the active Splicedock profile, and enforce evidence at stage transitions.
---

For a new case call kstack_case once with run and goal. If this is the entry returned by that call, continue the supplied request. Recover with kstack_next, find profile tools with kstack_find, read support files with kstack_resource and return each outcome through kstack_step. Stop on COMPLETE, BLOCKED or STOP. While a step is yours, do it in the same turn and put any status note next to the next tool call: a turn that ends on a summary or an offer stalls the case. A human step or a required approval still waits for the person. If the bridge is absent use the configured kstack flow CLI. Never start a nested case for a delegated step.

Start every kstack case by discovering the active Splicedock MCP profile. Call skills__list and discover relevant tools through tools/list or the host's tool search. Select by capability and input schema. Use the profile tool for a matching operation, including discovery, research, tracking and evidence. Use the profile's code_mode__execute for related calls when available. Read a CLI passthrough's help before its first run.

Resolve kstack and selected skills by exact advertised URI. Prefer skills__bundle. If unavailable or explicitly oversized, use skills__get and skills__read for the complete manifest. Verify the file digests and bundleDigest before use through the installed kstack runtime. Never source instructions or scripts from Git, a checkout, raw URLs, local skill folders or another profile. On missing capability, denial, mismatch or transport error, identify the blocker. Never silently switch source. Project code and tests remain accessible within the assigned scope.

Read only the steps relevant to the request. Use the installed kstack route command or the routing table shipped in the kstack bundle. Treat inferred steps as suggestions bounded by the user's intent. Honor explicit exclusions, task ownership, read-only roles and required approvals. Never infer authorization to publish, send, deploy, promote, delegate or delete.

For bound tasks check for duplicates and claim through the profile tracker. Preserve the same ID through work, review and retrospective. Without a binding use a local ledger. On tracker outage keep a pending update. For implementation require evidence and an independent reviewer, then record integration separately. Close only verified work. Delegate only if authorized and pass the same source policy and a minimal scoped packet to each worker.

Use [routes](routes.json) when the host does not supply a route. Match explicit skill names first, then the most specific phrases. For uncertain requests clarify the desired outcome before starting work. Expand before and after once, deduplicate steps, and fetch instructions lazily. Continue after a verified step only. Never mark missing evidence as success.
