---
name: critic-loop
description: Run an adversarial multi-persona review and iteration loop using real verification evidence until every critic approves, then hand off to /pr. Use when the user asks to run /critic-loop, review a branch/feature with real-user personas, iterate with adversarial subagents until green, or gate a PR on independent user critiques.
---
# Critic Loop

Run a generic, evidence-backed adversarial review loop using independent subagents that represent real users of the product. Iterate fixes until every critic approves with real passing verification, then hand off cleanly to `/pr`.

## When to Use

- The user invokes `/critic-loop` or asks to loop until adversarial user critics approve.
- A branch, feature, UI, API, or simulation change needs realistic end-user stress testing before opening a PR.
- Static code checks alone are not enough and you want real tests, builds, metrics, or live renders verified by distinct user lenses.

## Steps

1. **Define the critic panel (3 adversarial user personas).**
   Choose 3 non-overlapping, domain-appropriate real users before spawning critics. For example:
   - **Core operator / systems user:** cares about reliability, invariants, edge cases, data integrity, error handling, and operational cost.
   - **Expert / domain tactician:** cares about correctness, balance, deep mechanics, real rules compliance, and meaningful skill expression.
   - **New or repeat end user / progression seeker:** cares about clarity, pacing, onboarding, reward/feedback loops, replayability, and frustration points.
   Adapt the 3 personas to match whatever product or repo you are shipping. Keep every critic **strictly read-only** (no edits, no commits, no pushes) so feedback stays independent.

2. **Gather real verification evidence first.**
   Before asking critics to judge behavior, run the real checks for the change (unit/integration tests, builds, CLI runs, summary metrics, or live viewport checks). Record exact pass/fail counts, commit SHA, and raw metrics. Static review can catch obvious blockers early, but never let a critic issue a final approval on unverified claims.

3. **Dispatch all critics in parallel.**
   Spawn one read-only subagent per persona in parallel, passing:
   - The exact target branch and commit SHA.
   - The specific files/areas to inspect plus the exact real verification output.
   - The product's hard constraints (conventions, invariants, performance/balance bounds, no-stubs policy).
   - A strict output contract: **`APPROVE` or `REVISE`**, score **`/10`**, **top 2 concrete strengths**, and **at most 2 specific actionable blockers** (separating real defects from minor polish nits).

4. **Triage and adapt in a bounded loop.**
   - If **every critic returns `APPROVE`** on the current SHA and real verification is green, exit the loop and proceed to step 5.
   - If **every critic returns `APPROVE`** but any real check fails, treat the failure as a blocker: fix the failing check, commit and push to the working branch (never push to `main` during the loop), and re-run verification on the new SHA before exiting the loop.
   - If **any critic returns `REVISE`**, fix only the concrete blockers (do not churn approved areas or gold-plate non-blocking nits). Commit and push to the working branch (never push to `main` during the loop), then **re-run real verification** (tests, builds, or metrics) against the new SHA.
   - Re-dispatch **all** critics in parallel on the new SHA with fresh evidence (blind to each other's verdicts). Approvals on an earlier SHA do not satisfy the exit condition.
   - Cap the loop at 3 rounds by default (configurable). If a blocker persists or critics conflict on a product trade-off, pause and surface the exact trade-off to the user instead of oscillating.

5. **Hand off to `/pr`.**
   Once all critics approve with real green verification on the final SHA:
   - Report a compact summary table or list: final SHA, verification result, and each critic's verdict and score.
   - Invoke `/pr` (or prepare the PR handoff per repo conventions) including the critic verdicts and real test evidence. Never push directly to `main`, force-push, or auto-merge without explicit user authorization.

## Gotchas

- **No rubber-stamping:** Instruct critics to be genuinely adversarial and reject dead features, broken invariants, misleading UI, or weak progression loops even when tests pass.
- **Keep critics isolated and read-only:** A critic that edits the branch stops being independent and muddies the loop.
- **Evidence beats prose:** Re-running tests after every fix catches silent regressions (like borrow-checker errors or broken metrics) before critics re-review.
- **Avoid infinite churn:** Non-blocking nits go into a short follow-up list; only real blockers force another iteration round.
- **Respect repo guardrails:** Keep single-branch isolation, avoid touching unrelated files or `main`, and never claim verification succeeded until tool output confirms it.
