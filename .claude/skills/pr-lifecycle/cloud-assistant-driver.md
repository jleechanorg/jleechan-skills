# Cloud-assistant PR driver

Use this checklist with the [canonical lifecycle](SKILL.md). It does not waive repository rules, holds, approvals, or evidence gates.

1. Before coding, record the single writer, requested behavior and edge cases, and the production delta budget from [PR quantity control](../pr-quantity-control/SKILL.md). Preserve live holds and other writers' paths.
2. Before every push, compare the entire diff against each acceptance criterion and known reviewer edge case. Run affected local tests and negative controls; record commands, results, and unverified checks. Batch known fixes instead of drip-pushing. After a fix push, the author requests re-review immediately at the new full head and records the finding's disposition; old votes do not carry forward by default.
3. If a paired preview applies, pin full backend and frontend SHAs. Check for an equivalent active run before dispatching. Do not push over a valid in-flight preview; if it is already invalid, record why and replan. Verify the pair actually served before admitting the preview evidence.
4. At Stage 5, bind the candidate's full base and head, effective diff, and evidence to the exact revision. Reconcile independent source quorum and the evidence gate, including actual applicable CI and skipped checks, before admitting a separate cold closer. Freeze only under the [closing contract](final-approval.md).
5. Reviewer handoff is binary: READY FOR REVIEW with exact base/head, scope, links and hashes, or WITHHELD with the specific missing receipt, responsible role, and resumption condition. Neither handoff authorizes merge.
