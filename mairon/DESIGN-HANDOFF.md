# MAIRON design handoff

MAIRON is a proposed review hub for coordinating pull requests. It would show what needs a decision, the evidence behind the request, and exactly which revision an approval covers. This file records the design boundary; it does not implement the hub or change repository policy.

## Review evidence and permission are separate

- Record review and test evidence against the original revision and its scoped claims. Reuse it only where the governing policy permits and the intervening changes do not invalidate those claims.
- Resolve governing policy from repository rules and the protected base revision, not from files changed by the candidate PR.
- An authenticated decision names the repository, PR, head commit and action. If the head changes, obtain fresh authorization unless the governing policy explicitly permits reuse for that specific decision.
- Re-read the candidate head, required checks and mergeability before an authorized merge. Use the authorized commit as the expected head so the operation cannot move to another revision.
- A chat or mobile notice can deliver a request or result; its text or tag is not proof of the authenticated decision. Missing or contradictory policy does not authorize an automatic merge.

## Before implementation

Reconcile the full spec, schemas and mock inventory with the implementation owner, then have a different reviewer approve the final design. Review the eventual draft at its exact head. This PR has no app, build, install, merge automation or policy change.
