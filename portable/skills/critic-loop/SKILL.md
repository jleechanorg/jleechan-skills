---
name: critic-loop
description: Run three independent, adversarial reviews of a saved design or supplied implementation evidence.
---
# Critic loop for a saved design

Give three independent read-only critics distinct user lenses and the same exact saved design, mocks/examples and acceptance criteria. They inspect those artifacts and return APPROVE or REVISE with a score out of 10, two concrete strengths and all blockers ordered by severity, with nits separate; plans and mocks are not evidence of working product behavior.

When called by `/sq` or `/ironclad` for these reviews, use three independent read-only critics with distinct user perspectives. At design time, inspect the saved spec, exit criteria, proof plan and pinned artifacts. At completion, run a separate panel against the actual evidence and implementation revision for each saved criterion. Design verdicts do not carry over. Require three approvals on the current inputs. If a critic is missing or proof is insufficient, report the affected phase incomplete.

Return the verdicts and findings to the caller. These reviews stop here, without running product checks, editing, committing, pushing or invoking `/pr`.

The owner resolves blockers and resubmits changed inputs within the caller’s limit or three rounds. Record each verdict against the phase, saved design hash and reviewed evidence. No tracker, cmux or additional Advice steps.
