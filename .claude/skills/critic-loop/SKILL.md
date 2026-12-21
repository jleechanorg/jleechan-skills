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

## Read-only design and evidence reviews

When called by `/sq` or `/ironclad` for these reviews, use three independent read-only critics with distinct user perspectives. At design time, inspect the saved spec, exit criteria, proof plan and pinned artifacts. At completion, run a separate panel against the actual evidence and implementation revision for each saved criterion. Design verdicts do not carry over. Require three approvals on the current inputs. If a critic is missing or proof is insufficient, report the affected phase incomplete.

Return the verdicts and findings to the caller. These reviews stop here, without running product checks, editing, committing, pushing or invoking `/pr`.

## Standalone workflow

1. **Define the critic panel (3 adversarial user personas).**
   Choose 3 non-overlapping, domain-appropriate real users before spawning critics. For example:
   - **Core operator / systems user:** cares about reliability, invariants, edge cases, data integrity, error handling, and operational cost.
   - **Expert / power user:** cares about correctness, trade-offs, core workflows, specification compliance, and real-world effectiveness.
   - **New or repeat end user:** cares about clarity, pacing, onboarding, feedback loops, sustained usefulness, and friction points.
   Adapt the 3 personas to match whatever product or repo you are shipping. Keep every critic **strictly read-only** (no edits, no commits, no pushes) so feedback stays independent.

2. **Gather real verification evidence first.**
   Before asking critics to judge behavior, run the real checks for the change (unit/integration tests, builds, CLI runs, summary metrics, or live viewport checks). Record exact pass/fail counts, commit SHA, and raw metrics. Static review can catch obvious blockers early, but never let a critic issue a final approval on unverified claims.

3. **Dispatch all critics in parallel.**
   Spawn one read-only subagent per persona in parallel, passing:
   - The exact target branch and commit SHA.
   - The specific files/areas to inspect plus the exact real verification output.
   - The product's hard constraints (conventions, invariants, performance/resource bounds, no-stubs policy).
   - Each critic opens the actual artifacts at that SHA (the diff, the running build, the rendered frames, or the raw logs). A verdict based only on the orchestrator's summary does not count.
   - A strict output contract: **`APPROVE` or `REVISE`**, score **`/10`**, **top 2 concrete strengths**, and **every blocker you would withhold approval for, ordered by severity**, kept separate from polish nits. In later rounds, raise a new blocker only if the fix introduced or exposed it, or say why it was missed earlier. Hold the same bar across rounds.
   - **Auditable rationale and logs:** Require a concise, evidence-linked rationale for each verdict and every blocker. Preserve each critic's complete authored response in an immutable per-critic, per-round record keyed to the exact SHA. Treat “reasoning” as the critic's explicit final explanation; never request or persist hidden chain-of-thought or private scratchpad content.
   - **Record contents and location:** Store one record at `<private-evidence-root>/critic-loop/<40-hex-SHA>/round-<n>/<critic-id>.md`, using the assigned private evidence lease from [`scratch-space`](../scratch-space/SKILL.md). Before lease cleanup, hand off each record through the authorized durable private evidence route, including on budget, blocked, or disagreement exits. Keep private record paths and content in private handoffs; publish only sanitized, policy-permitted links and summaries. Include the seat/persona, model/runtime, round, prompt, UTC dispatch and return times, evidence inputs with hashes or stable references, full authored response, and status/reason if blocked or missing; never invent a verdict. Include the resolved private path and record digest in the private handoff and preserve records through `/pr`'s evidence route.
   - A separate list for requests outside the stated hard constraints (for example, "needs new art" when the constraint is no new art), kept apart from blockers. A critic may still return `REVISE` if the target cannot meet the bar inside the constraints.

4. **Triage and adapt in a bounded loop.**
   - If **every critic returns `APPROVE`** on the current SHA and real verification is green, exit the loop and proceed to step 5.
   - If **every critic returns `APPROVE`** but any real check fails, treat the failure as a blocker: fix the failing check, commit on the working branch (pushing only when repo rules or the user call for it; never push to `main` during the loop), and re-run verification on the new SHA before exiting the loop.
   - If **any critic returns `REVISE`**, fix only the concrete blockers (do not churn approved areas or gold-plate non-blocking nits). Commit on the working branch (pushing only when repo rules or the user call for it; never push to `main` during the loop), then **re-run real verification** (tests, builds, or metrics) against the new SHA.
   - Re-dispatch **all** critics in parallel on the new SHA with fresh evidence (blind to each other's verdicts). Approvals on an earlier SHA do not satisfy the exit condition.
   - Honor any round, time, or cost budget the user states; otherwise cap at 3 rounds. At the budget, stop and report each critic's last verdict with its SHA, the unresolved blockers, and the evidence. Do not report the target as approved. If a blocker persists or critics conflict on a product trade-off, pause and surface the exact trade-off to the user instead of oscillating.

5. **Hand off to `/pr`.**
   Once all critics approve with real green verification on the final SHA:
   - Report a compact summary table or list: final SHA, verification result, and each critic's verdict, score, articulated rationale, and record reference.
   - Invoke `/pr` (or prepare the PR handoff per repo conventions) including the critic verdicts and real test evidence. Never push directly to `main`, force-push, or auto-merge without explicit user authorization.

## Gotchas

- **No rubber-stamping:** Instruct critics to be genuinely adversarial and reject dead features, broken invariants, misleading UI, or broken end-to-end workflows even when tests pass.
- **Keep critics isolated and read-only:** A critic that edits the branch stops being independent and muddies the loop.
- **Evidence beats prose:** Re-running tests after every fix catches silent regressions (like type/compile errors or broken metrics) before critics re-review.
- **Avoid infinite churn:** Non-blocking nits go into a short follow-up list; only real blockers force another iteration round.
- **Respect repo guardrails:** Keep single-branch isolation, avoid touching unrelated files, and never claim verification succeeded until tool output confirms it.
