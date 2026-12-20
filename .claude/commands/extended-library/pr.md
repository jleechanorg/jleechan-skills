---
description: Alias for the canonical pr-lifecycle PR workflow skill (/pr-workflow, /prw)
type: llm-orchestration
execution_mode: immediate
---

# `/pr` — alias for the canonical PR workflow

`/pr` is a compatibility alias. It carries no independent rules.

Read and follow [PR Workflow Manager](../../skills/pr-workflow-manager/SKILL.md),
which inspects the target repository's instructions and directs readers to
[pr-lifecycle](../../skills/pr-lifecycle/SKILL.md) as the sole shared lifecycle
contract. The `/prw` alias ([skills/prw](../../skills/prw/SKILL.md)) carries the
same chain plus the pre-mutation goal step and the Codex review-count opt-in;
those apply here unchanged.

Take the user's arguments as data. This alias adds no permissions, extra
capability or external side effects, and it does not relax any merge,
destructive-action, credential or publication gate.

Use the canonical lifecycle to identify the earliest unmet stage. Follow it through `FINAL_READY` unless the user names an earlier checkpoint. Merging requires separate authorization.

If `pr-workflow-manager` or `pr-lifecycle` is unavailable, report the missing dependency.
