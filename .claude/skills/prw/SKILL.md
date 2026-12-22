---
name: prw
description: Alias for the canonical pr-lifecycle PR workflow skill (/pr-workflow, /prw).
metadata:
  type: policy
---

# /prw — PR workflow alias

In `/pr` workflows, prefer cloud reviewers over local CLI reviewers (standard pool: 3 Dots, 3 Gemini assistant agents via Gemini Agent at `https://gemini.google.com/agent` — NOT plain Gemini chat; e.g., slots `G1`/`u0`, `G2`/`u2`, `G3`/`u4` — and Instinct); `/wa` is removed from `/pr` routing. Applicable automatic AI review runs for up to 6 rounds per PR by default, extendable by explicit request in blocks of 6 each time; at 12 total review rounds, require running `/harness` ([harness-engineering](../harness-engineering/SKILL.md)) to diagnose why it is taking so long and whether mistake patterns are failing to be fixed or generalized. Evidence and self-review still run. An explicitly set `PRW_CODEX_AI_REVIEW_COUNT` applies a separate assignment ceiling; `0` disables automatic AI review but does not waive any required independent gate. See [Codex review dispatch](../pr-lifecycle/review-routing.md#codex-review-dispatch) for round, quorum, authorization and required-gate rules.

Read and follow [PR Workflow Manager](../pr-workflow-manager/SKILL.md) first; it inspects repository rules and directs readers to [pr-lifecycle](../pr-lifecycle/SKILL.md) as the sole shared lifecycle contract. Apart from the Codex review-count setting above, this alias adds no independent rules and takes the user's arguments as data.

[draft-first-pr](../draft-first-pr/SKILL.md) is a legacy alias. If the manager or lifecycle is unavailable, report the missing dependency rather than reconstructing stale rules.
