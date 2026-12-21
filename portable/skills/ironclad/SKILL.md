---
name: ironclad
description: Harden the acceptance criteria and proof plan in a saved /sq design, without starting implementation.
---
# Ironclad for a saved design

Read the exact saved design and proof plan. Keep the requested outcome and scope; make each criterion observable, with a specific check, expected result and artifact. For claims of improvement, define the matched baseline and what would falsify the claim. Distinguish design examples from actual implementation evidence.

An independent read-only reviewer returns PASS or WITHHELD with checked criteria and findings bound to the saved design hash and pinned artifacts. Resolve findings and get a fresh passing review after material edits.

## Critic review of exit criteria

- **Design.** When reviewing a saved spec, invoke [/critic-loop](../critic-loop/SKILL.md) on the spec, exit criteria, proof plan and pinned examples or mocks. Keep the independent Ironclad check separate from the three critics’ verdicts. If `/sq` requests the same panel, record it once and reuse it only for the identical design hash and inputs.
- **Implementation evidence.** For medium and large specs, when evaluating completion, run `/critic-loop` again. Give critics the saved criteria, the implementation revision and the actual evidence for each criterion. Require all three critics to approve the match. Missing or contradictory evidence leaves the criterion unverified. Design approval never satisfies this check.

Keep both reviews read-only. Bind each verdict to its phase and inputs. Recheck affected verdicts after material changes. A missing critic or unresolved blocker leaves that phase incomplete.

Review only the supplied artifacts. Do not start implementation, product tests, tracking, cmux, commits, pushes, PR handoff or additional Advice.
