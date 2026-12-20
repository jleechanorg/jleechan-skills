# /sq design exit criteria and evidence plan

## Outcome

A completed `/sq` design has independent passing `/ironclad` and `/critic-loop` reviews of the saved design and an upfront proof plan for implementation. Both the canonical and fresh portable installs can run these design-only reviews.

`/ironclad` invokes `/critic-loop` on the saved specification, criteria and proof plan. `/sq` invokes both design gates directly and may reference one matching critic panel receipt from both calls, while keeping ironclad's criteria check independent from the critics. For medium and large specs, Ironclad runs a separate critic panel at implementation evaluation. It checks each exit criterion against the actual evidence for that revision. Missing evidence blocks completion even if the design passed. This later evaluation runs outside `/sq`.

## Non-goals

No product implementation, tracker or cmux execution, deployment, or change to PR reviewer or merge authority. This does not make critic review a standing requirement for other PRs.

## Acceptance

- Mandatory gate verdicts identify the actual saved design and pinned artifacts. A missing gate or unresolved blocker stops design completion. A material edit needs a fresh pass, and changed criteria return to the implementation plan and its TDD check before Advice.
- A medium UI-only design supplies a detailed user story and a pinned visual mock. A medium mixed design also includes the complete realistic backend request and response, and any claimed persistence before and after. Planned targets are not proof of built behavior.
- A fresh portable install resolves `/sq`, its wrapper and both gate entry points. The manifest verifies their bytes and the inventory records both as unresolved portable derivatives, without deciding a future catalog consolidation.

## User story

A developer preparing a design can see what reviewers must approve and what the implementer must later demonstrate, without starting implementation during planning.

## Proof plan

Verify that both `highlights` and `highlights-prw` resolve the two review dependencies and that a clean default install contains them. Run `git diff --check`, `python3 scripts/verify_portable_skills.py portable`, the portable installer and its tests, and the inventory disposition contract. Independently trace the UI-only and mixed scenarios through both wrappers. Verify hosted contract tests on the candidate.

## Mock

No product or rendered interface changes. The pinned mock requirements describe future design artifacts only.

## Risk

A missing portable dependency or inventory entry can block installation or design completion. Use a fresh install and review the installed alias dependency chain; do not waive the missing gate or rewrite the inventory's prior disposition decisions.
