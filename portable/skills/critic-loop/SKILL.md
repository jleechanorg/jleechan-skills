---
name: critic-loop
description: Run three independent, adversarial design critiques on a saved /sq design before implementation.
---
# Critic loop for a saved design

Give three independent read-only critics distinct user lenses and the same exact saved design, mocks/examples and acceptance criteria. They inspect those artifacts and return APPROVE or REVISE with a score out of 10, two concrete strengths and all blockers ordered by severity, with nits separate; plans and mocks are not evidence of working product behavior.

The design owner resolves blockers in the documents and sends the new revision to all critics, within the caller's limit or three rounds. Record their verdicts against the saved design hash. If any critic is unavailable, has not approved, or a blocker remains, report the design incomplete. This portable entry point is design-only: no tracker, cmux, implementation, product tests, commits, pushes, PR handoff or additional Advice; other modes need the canonical skill.
