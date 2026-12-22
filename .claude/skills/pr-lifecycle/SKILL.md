---
name: pr-lifecycle
description: "Lifecycle contract for opening PRs, driving them green, and fixing CI. Triggers on: opening a PR, driving a PR to green, fixing CI on a PR, /green, /es, /er, /advice on a PR."
metadata:
  type: policy
---

# PR Lifecycle

This is the self-contained generic lifecycle contract. [PR Workflow Manager](../pr-workflow-manager/SKILL.md) is the command and branch entry point; keep its draft, stage, evidence-applicability and safety guidance in sync with this file.

## Codex review dispatch

For `/pr` workflow review dispatch across drivers, **prefer cloud reviewers over local CLI reviewers**: the standard capacity pool is **3 Dots**, **3 Gemini assistant agents** via **Gemini Agent** (`https://gemini.google.com/agent`, NOT plain Gemini chat; e.g., configured slots `G1`/`u0`, `G2`/`u2`, `G3`/`u4`), and **Instinct** (7 routes total). `/wa` (`/web-advice`) is removed from `/pr` workflow routing and defaults (the standalone `web-advice` skill remains separate).

Before selecting a review route, apply [the Codex review dispatch policy](review-routing.md#codex-review-dispatch) when the originating PR driver is Codex, including its delegated runtimes. All `/pr` review workflows default to at most **6 review rounds per PR**, extendable by explicit request in **blocks of 6 each time** (for example, 6 → 12 → 18); **at 12 total review rounds, require running `/harness`** ([harness-engineering](../harness-engineering/SKILL.md)) to diagnose why the PR is taking so long and whether mistake patterns are failing to be fixed or generalized. Each round must account for its applicable seats across stages, and an explicit assignment ceiling does not waive a required independent gate. The policy limits automatic dispatch, not evidence collection or self-review, and does not replace the shared-default or repository rules for each seat's scope, quorum, evidence, or qualifications.

Before a candidate's first review dispatch, apply the access-smoke rule in [advice's candidate checks](../advice/reviewer-selection.md#candidate-checks-fan-out-and-fallback). The same rule applies to each driver and selected seat across PR workflows and stage driving.

## Terminal goal and first-screen contract

An unqualified `/prw` (`/pr-workflow`) defaults to driving the PR to **`FINAL_READY`** across all applicable Stage 5 gates, unless explicitly requested earlier. One session goal covers all PR work.

- **Session Goal:** Detect capability through the supported CLI interface (native goal tool/API when available, or [cmux-goal](../cmux-goal/SKILL.md) when hosted in cmux; do not build a new controller, stop hook, scheduler, or deterministic policy engine). If supported and absent, automatically activate one task-scoped native session goal covering the requested PR(s) and accepted session PR work through `FINAL_READY` (or an explicit earlier user endpoint). Reuse a matching existing goal without recreating it; preserve an unrelated active goal unless the user explicitly authorizes replacement; do not create per-PR duplicate goals. Never revive or re-install a goal the user cleared, paused, or stopped without a fresh explicit instruction. When unsupported or unavailable, fall back cleanly to the driver and PR obligation/execution record without claiming native goal activation or blocking authorized work. Verify actual persisted goal state/readback and functioning ownership/resumption separately rather than treating goal prose, a printed `/goal` line, or command delivery as activation.
- **First-screen goal line (mandatory):** print exactly one of `Goal: activated via <cmux|tmux|native> (readback ok)`, `Goal: already active (reused|preserved-different)`, `Goal: not set (<reason>)`, `Goal: unsupported (<reason>)`, or `Goal: unverified (<reason>)` before the first PR-mutating action. Under plain tmux, use [cmux-goal](../cmux-goal/SKILL.md) § tmux (`bin/self_goal.py set`, run only in the [manager's verified isolated mode](../pr-workflow-manager/SKILL.md#terminal-goal-and-entry-contract)), which prints that line itself; silence is a contract violation. Read-only prerequisite inspection (including condition clause probes) may precede activation; activation and its truthful `Goal:` line must precede the first PR-mutating action (push, label, comment, edit). Write a user-set earlier stop or read-only limit into the goal condition as an "or" alternative, never as an extra required conjunct, so the Stop hook cannot deadlock.
- **Checkpoints vs. Completion:** PR creation, pushes, first approval, undrafting, and stage labels are intermediate checkpoints—never completion.
- **Separation of Authorities:** `FINAL_READY` certifies required obligations, checks, and receipts are complete. Merging requires separate authority under `~/.codex/AGENTS.md` § Merge safety and repository policy. If authorized, merge executes immediately before optional reporting.
- **Exit Conditions:** Return a final response only when:
  1. `FINAL_READY` is verified (and merge executed if authorized); or
  2. No authorized action remains, and an exact blocker, owner, and wake condition are recorded.

## Continuation through the requested endpoint

Execute the PR's next unmet obligation continuously through `FINAL_READY`. Status replies do not end the request: refresh live state, answer briefly, then resume. Own started jobs and delegated lanes through `parallelize-to-ceiling`; integrate their artifacts. Stop only at the requested endpoint, user stop, or genuine external blocker. Missing reviewer votes are not such a blocker: once the order of attempts is finished, check [eligible cold source substitution](final-approval.md#source-votes-when-external-lanes-are-blocked); if votes still fall short, run the [self-review fallback](review-recovery.md#self-review-fallback-when-independent-votes-cannot-be-obtained); the `blocker` record described below then names only the withheld final approval while other work continues. After a quota or rate-limit error, a restart or a dead lane, re-read the execution record and live PR state and re-validate it against the current head, and resume the earliest unmet obligation in that turn without waiting for a nudge (unless the user stopped or redirected), replacing the lane or using another eligible seat under [the advice identity and counting rules](../advice/SKILL.md#identity) and [candidate access checks](../advice/reviewer-selection.md#candidate-checks-fan-out-and-fallback). Use current timestamped health evidence for a replacement seat. If only liveness is unknown and the other access prerequisites are verified, use that rule for the next eligible seat's ordinary first authorized dispatch, including during recovery. Votes retain their candidate binding and canonical independence/class caps; a shared quota blocks every affected seat. If no eligible available seat can fill the remaining review within the authorized dispatch budget, state the evidenced constraint once as the `blocker` with its exact unblock condition (account quota reset, resource availability or missing authorization) and watch that condition instead of asking again. Print one line rendering the current stage (six-stage repositories) or lifecycle phase and the [execution record](review-records.md#execution-record): `next_action`, `owner`, `job_handle` and `wake_condition`, or the `blocker`. Print it at each stage change, at least every 15 minutes during a wait (alongside a source check, never as a standalone ping), and to close a turn that ends before the endpoint (the exit conditions above still decide whether it may.

## Precedence and scope

Target repository instructions (`AGENTS.md`, `CLAUDE.md`) take precedence within their domain. Apply shared defaults only where silent; never remove a local requirement or infer an ungranted exception. A repository or operator PR overlay refines these defaults as described in [pr-workflow-manager](../pr-workflow-manager/SKILL.md#one-operational-contract). Bind head repository, branch, SHA, and base from live PR metadata (`gh pr view`).

### Existing authorization and prepared plans

An existing user or standing authorization keeps covering the same action, target and outcome within its stated spending, request and retry bounds. Re-pin and review each newly prepared plan or plan SHA before execution; that is an integrity check, not a request for renewed human approval. A required validation or evidence step does not itself authorize extra paid work; obtain new authority only for paid work outside the authorized scope or beyond its bounds. Other merge, security, retry, source-integrity, budget and evidence gates can still block execution.

## The autonomous completion loop

Use the [selected route](review-routing.md) and repository policy to identify required obligations; conditional gates become required when their changed-claim or route conditions hold. Keep optional polish and telemetry off that critical path. Execute the next unmet obligation in the existing [ledger](review-records.md#unified-obligation-and-review-ledger) through this cycle: no parallel checklist or new controller.

1. **Refresh and Choose the Next Action:** On every event or resume, first re-read live PR state (head, base, checks, comments, merged/closed, other writers); stop work already satisfied, closed or owned elsewhere. Then read the earliest unmet [Review Ledger](review-records.md#unified-obligation-and-review-ledger) gate and actual returned artifact:
   - **Missing review input:** produce or retrieve exactly that input; independent work continues. Incomplete packets never approve.
   - **Truncated read:** the same reviewer recovers unread ranges within its attempt deadline ([review-recovery.md](review-recovery.md#reviewer-timeout-and-completion), [static-review](../static-review/SKILL.md), [advice](../advice/SKILL.md)); partial votes never combine.
   - **Failed claim or confirmed defect:** inspect its source or artifact. For every confirmed in-scope defect, including nonblocking defects, [name the failure class, find every in-scope instance and fix them all](review-routing.md#change-impact-review-and-test-depth). Close the class only after verifying the fix on every affected path. Prove required claims. Narrow unsupported optional claims honestly. Rewriting alone is not a fix. Nonblocking findings do not hold merge.
   - **Stale or ambiguous premise:** verify against current source; seek reviewer correction before dependent edits, never fabricating fixes or silently discarding findings.
   - **Candidate or base changed:** inspect the complete delta; request only affected judgment per [review-routing.md](review-routing.md#sha-binding-rule-critical--applies-to-every-gate-in-this-chain).
   - **Verdicts applicable, next action authorized:** name and start the earliest unmet required action now; optional polish stays off the critical path.
   - **Proven hold:** only after the ordinary recovery options (retry, another eligible seat or route, a fresh probe of a saved session or preview) were tried through a safe, authorized attempt or availability check (a read-only probe or an actual try that spends nothing unapproved) and the failure was observed, or, where trying the action would be unauthorized or unsafe (forbidden action, unapproved spend, an action that cannot be undone), after citing a verifiable source-grounded boundary (the exact rule, grant limit or missing authority, as a pointer a reviewer can open) and showing how it applies to this specific action; a bare statement or relayed claim of a boundary does not qualify. Authority: user-approved proposal dated 2026-11-28; the verifiable-boundary wording was added in review. Record that evidence, the handle, blocked action and resumption trigger; continue independent authorized work.
   While subagents, reviewers or CI run, first do every authorized step not needing their result (publish finished evidence, record received receipts, dispatch the next obligation). Only when none remains, make one longest-timeout wait or yield; never repeat short waits, sleeps or status pings. Before that wait or yield, read each outstanding result at its source (the seat's output file or exit status, the job handle, the PR's reviews and checks); a result already there is a return. The wait itself watches those sources, checking each at least once every 5 minutes, and ends at the first arrival or deadline, never only on a relayed message. An acknowledged dispatch is not pickup: verify actual reviewer/job start, record its handle and callback or resume mechanism, and keep ownership through returned artifacts.
2. **Own Asynchronous Work & Dependencies:** Record each actual job handle and verified callback or resume mechanism in the current execution record; written wake conditions alone do not cause resumption. Retain ownership of blocking dependency PRs through their required endpoint or verified accepted handoff; delivery alone does not unblock the parent. While waiting, integrate completed artifacts and begin any authorized next obligation that does not depend on the outstanding result.
3. **Synchronize Presentation:** Derive title, labels, and description ledger from verified current obligations. When live markers lag, synchronize them from the verified obligations without reopening source/prose review solely for that lag. Synchronize at each stage or phase transition, before the next obligation's work starts. Synchronization and published-state readback remain required; missing, stale, or unreadable required receipts keep the underlying gate open. Apply [document-standards' PR body owner](../document-standards/SKILL.md#pr-body-prose-review-and-publication) to review proposed prose and verify publication.
4. **Final Readiness and Merge:** `FINAL_READY` is reached only when every applicable draft and closing obligation passes, the governing [CI gate](../pr-green-definition/SKILL.md) is satisfied at the current head (including any applicable documented exception), the [independent final stamp](final-approval.md#closing-reviewer-and-stamp) is valid, and required receipts are published and read back from the PR. Synchronize the final presentation and verify it reflects those facts (scoping readiness strictly to the PR's own applicable obligations, while keeping additional unreviewed runtime or measurement closure claims marked `UNVERIFIED` per [review-records.md](review-records.md#unified-obligation-and-review-ledger) without holding the PR for an optional report). For applicable visual claims, confirm published media renders in the PR body per [evidence standards](../evidence-standards/SKILL.md#uimedia-proof), and confirm video visual review accounts for every decoded source frame per [visual verification](../visual-verification/SKILL.md).
   Where repository policy requires video playback for an action/result claim, require the receipt to state the actual inspection/playback method and covered action-to-result time range; neither sampled frames nor all-frame image analysis substitutes for playback. If required playback is unavailable, keep that claim `PENDING` while retaining useful sampled observations; structural receipt checks prove presence, not perception.
   - **Headline claim-to-proof check before `FINAL_READY`:** This check also applies before any interim report that presents the PR as complete, ready or awaiting approval (such checkpoints are still not completion); that report carries each headline claim as proven (with its proof link) or `UNVERIFIED`, and each review verdict with reviewer and SHA. Before synchronizing `FINAL_READY` (or closing a broader task claim alongside a PR), check each headline claim directly against its actual proof:
     - **Real caller for activation/runtime claims:** A test harness exercising a substitute helper function or synthetic state proves only that helper's logic, not the real CLI/caller entry point; runtime activation and continuation must be observed through the actual supported caller.
     - **Source events and arithmetic for metrics/reports:** Trace headline numbers to raw source timestamps/events, verify timestamp subtraction per attempt, leave unobserved intervals `UNKNOWN`/`null` rather than `0`, avoid keyword/repo heuristics for route claims, and label pre-change window cutoffs as baselines rather than post-change effect.
     - **Exact reviewed artifacts for coverage:** Approving a PR diff covers only the exact files and SHA reviewed, never separately generated audit scripts, measurements, or external closure claims outside that diff.
     Missing proof stays `UNVERIFIED`; a stage label or narrower file approval cannot fill it.
   Before merging, re-read the live review state at the exact head, including bot reviews and inline comments and any open `CHANGES_REQUESTED` decision; triage each open item (fix it, or record a reasoned disposition) without making advisory bots a gate or a wait. Authority: user-approved proposal (iMessage, 2026-11-28 15:11, approved 15:17). Then populate a missing `merge_authorization` field from applicable authority already in hand and revalidate its conditions against the exact head and counted delta, including any size tier; never repeat an approval question already answered for this scope. Once `FINAL_READY` is verified and merge authority holds at the exact head and `merge_authorization: authorized` is recorded, execute the merge immediately before optional post-merge reporting, telemetry snapshots, or secondary bookkeeping so optional bookkeeping cannot delay an authorized merge (while mandatory pre-merge gates, exact-head verification, and required receipt publication/readback still precede merge).

**Handoff transitions:** The active driver owns both handoffs without an unattended gap:
- **Evidence ready to review start:** When required proof is complete and readable at the candidate SHA (`evidence_ready_at`), dispatch the required review immediately (`review_requested_at`) and verify actual reviewer pickup (`actual_review_started_at`); acknowledgment alone is not review start.
- **Reviewer return to next action:** Immediately on reviewer return (`review_return_at`), start the next substantive action (`next_substantive_action_started_at`): apply supported fixes, advance the stage, or execute an authorized merge. Keep any independent authorized work moving while another result is pending.

## Canonical lifecycle

Cloud-assistant drivers: use the [pre-push and handoff checklist](cloud-assistant-driver.md) alongside this lifecycle.

```
DRAFT
  → Route selection & exemptions (qualified Markdown instruction-only route skips separate /es and /er; documentation allowlist exempts /er but retains applicable /es)
  → When pinned source ready: Table-selected source review PASS @ SHA
      (runs concurrently with independent evidence work;
       votes still short once every seat in the order of attempts has a receipt or an evidenced skip reason:
       self-review fallback for this gate only, final approval withheld)
  → For routes requiring evidence:
      1. Complete evidence bundle (/es @ SHA; early preflight != final PASS)
      2. Required independent visual findings (/visual-verification PASS @ SHA, for visual claims)
      3. Closing evidence review (/er PASS @ SHA, adjudicating evidence + visual findings)
  → Mark ready-for-review (gh pr ready <N>)
  → /ready work: /green, comments, conflicts, regressions
  → Final closing /er and source review coverage applicable to candidate
  → Separate cold adversarial final stamp and PR readback
  → FINAL_READY
  → Separate merge authorization
```

## Draft-phase final acceptance gates (in order)

Before undrafting (`gh pr ready <N>`), select route and satisfy applicable gates:

1. **Route selection and exemptions** — Classify the diff under [review-routing.md](review-routing.md). Positively qualified Markdown instruction-only changes do not force separate `/es` or `/er` adjudication; they satisfy draft review through route-defined scenario review(s) and Markdown structure checks. Ordinary documentation-only exceptions under [exceptions.md](exceptions.md) exempt `/er` under their exact allowlist, but retain applicable `/es` (proportionate diff/link/structure checks; no runtime proof added to ordinary docs merely by size).
2. **Concurrent source review** — Table-selected independent source review (`APPROVED at <SHA>`) can start as soon as pinned source is ready, running concurrently with independent evidence work. When its votes are still short once every seat in the order of attempts has a receipt or an evidenced skip reason, the [self-review fallback](review-recovery.md#self-review-fallback-when-independent-votes-cannot-be-obtained) satisfies this gate, and only this gate, for progress.
3. **Evidence bundle (`/es`)** — When evidence is required, prepare the complete evidence bundle bound to tested SHA per `../evidence-standards/SKILL.md`. An early evidence preflight checks artifact completeness, but is not final PASS.
4. **Independent visual findings (`/visual-verification`)** — When rendered-media review applies under the selected repository policy (or the shared default applies), an independent visual seat decodes media, inspects frames, and confirms `VISUAL APPROVED at <40-char-sha>` before closing evidence review (requiring two independent visual seats before undraft for headline visual claims unless a qualified one-vote UI route or explicit `SINGLE-SEAT` limitation applies, preserving independent author/evidence-seat rules per [review-routing.md](review-routing.md#visual-verification-and-seat-requirements)).
5. **Closing evidence review (`/er`)** — When `/er` is required, obtain closing evidence review PASS (not PARTIAL/FAIL/INCONCLUSIVE) under [review-routing.md](review-routing.md), adjudicating complete evidence and visual findings when those are required. Before `/er`, the expected evidence for UI and backend claims must already be declared in the specification (or, for a direct-to-`main` slice, its slice record); `/er` treats missing pre-declared expected evidence as an incomplete gate, not as ad-hoc output to accept.
6. **Undraft** — Execute `gh pr ready <N>` once all applicable draft-phase gates pass, with gate 2 met for progress by the [self-review fallback](review-recovery.md#self-review-fallback-when-independent-votes-cannot-be-obtained) when it applies, or earlier only under the preview-deploy exception below.

**Preview-deploy exception (early undraft):** When a repository's preview deployment workflow runs only on non-draft PRs (for example worldarchitect.ai's `.github/workflows/pr-preview.yml`, which triggers on the `ready_for_review` event and is gated on `pull_request.draft == false`) and a preview deployment is needed for evidence, the driver may run `gh pr ready <N>` before the draft-phase gates pass solely to trigger that preview. An early undraft under this exception passes no draft-phase gate, does not establish readiness, and grants no merge authority: every applicable gate above must still pass before `FINAL_READY`, `/ready` and closing obligations are unchanged, and merge still requires its separate authorization. In a repository opted into the [six-stage](six-stage.md#stage-title-and-labels) title/label convention, the stage tag/label keeps tracking the earliest unmet gate — an early undraft for preview does not advance the stage, and label sync rules are unchanged.

## Ready phase — finish `/ready`, then final reviews

Undrafting starts `/ready`; it does not establish readiness. Invoke `ready` for current-head `/green`, conflict resolution, and regression checks. Once ready-phase work stabilizes, complete final closing `/er` and source review coverage per [review-routing.md](review-routing.md). Reusing valid earlier approvals via delta assessment is permitted; duplicate reviews are not required when coverage applies. Then obtain the [independent final stamp and verified PR readback](final-approval.md#closing-reviewer-and-stamp). The coder cannot stamp readiness. Report `FINAL_READY` only when all closing obligations and stamp readback pass.

## Retained review integrations

Resolve and read `../advice/SKILL.md`. If absent, report `UNAVAILABLE` and keep dependent gates open; never invent a replacement runner or self-certify approvals. (`/wa` / `/web-advice` is removed from `/pr` workflow routing; the standalone `web-advice` skill remains separate.)

## Default PR route — `/prw`

Unqualified `/pr`, `/prw`, and `/pr-workflow` drive through the current `FINAL_READY` endpoint. An explicit earlier endpoint controls. Drive every PR through this route by default. UI and user-facing changes always use `/prw` unless an explicit human instruction overrides it for that PR. Lighter paths (documentation-only, qualified non-production changes, backup/mirror repos, or very small changes) drop intermediate stage transitions but retain all required checks, independent reviews, and merge authorization. When unsure, use `/prw`. See [review-routing.md](review-routing.md#default-pr-route-and-lighter-paths) for full lighter-path eligibility and exclusions.

## Coding lifecycle — scale layers to risk

Explore → outcome spec → TDD (failing test first) → unit/integration tests → correctness review → targeted fixes. Collect expensive evidence only after code stabilizes.

**Step 0 — pre-coding preflight.** Before writing any code, confirm that the PR can later be reviewed, run, and proved. Check all three items up front:

1. **Two independent AI reviewers.** Confirm access to at least two independent AI review channels or models: each must be reachable, authenticated, and not quota-exhausted. Record which two reviewers (or fallback reviewers) are live.
2. **Runtime, server, and evidence-gathering permissions.** Confirm every required runtime, server, and evidence permission: the local or remote dev/preview server can boot and is reachable; non-production test-account, database, or emulator access works (use self-serve disposable development or staging accounts where applicable); the authorized capture host or runner is accessible (browser/Playwright, game engine, or iOS simulator, whichever the proof needs); and git/artifact write permissions allow the needed pushes, such as private evidence bundles. If the change itself creates the server or service and no runnable version exists yet, check the underlying host, runtime, and permissions needed to start it instead, and start and smoke-test the new service once it exists.
3. **Proof-capture smoke test.** On any PR that will need visual, UI, or runtime proof, run a quick health and reachability smoke test of the proof-capture environment: launch the browser or Playwright runner, render a frame in the game engine, or complete a non-production test sign-in, whichever the planned proof uses, and confirm a sample capture is produced and readable.

If any check fails (a reviewer is down or quota-exhausted, a runtime/server/evidence permission is missing, or the capture host is down, overloaded, or degraded), fix or reroute it (for example to a fallback reviewer or another authorized account or capture host) **before coding**, so green PRs never pile up unreviewed or unprovable. Record the preflight receipt (reviewers live, permissions confirmed, capture smoke result, and any reroute) in the execution record. Authority: the operator's 2026-12-18 instructions to smoke-test proof capture first and to verify two AI reviewers plus all runtime, server, and evidence permissions before coding. This preflight checks that review, runtime, and capture can work; full reviews and evidence are still collected after code stabilizes. Procedure, receipt format, and the failure/reroute playbook: [preflight](../preflight/SKILL.md); run a repo-specific preflight checklist afterward when the repository or an installed plugin provides one.

## Merge authorization

Merge authorization follows the shared size-tiered rule in `~/.codex/AGENTS.md` § Merge safety and explicit target-repository policy. This skill neither requires nor waives a human `MERGE APPROVED` phrase where the governing rule does not; explicit local approval requirements stay in force. The [execution record](review-records.md#execution-record)'s `merge_authorization` records which of these sources applies, with its quote; it adds no requirement beyond them. Earlier-SHA review applicability for readiness does not satisfy a stricter exact-head condition on a separately authorized automatic-merge route; keep that merge condition unless the human explicitly changes it. Readiness or this refactor grants no new permission.

**Standing-approved closeout.** The coder owns the PR from start through CI green and, when the selected route requires it, captioned proof bound to the exact head, including undrafting, fixing CI, and publishing the proof; 'PR open + CI green' is not a handoff point. On a repository with standing merge approval, an independent closer (an assistant or reviewer who did not author the code) performs the final verification at the exact head and, once every applicable gate passes, executes the merge immediately with atomic reviewed-head enforcement (`--match-head-commit` or equivalent). Do not hold such a PR for unavailable or slow review seats when the route's fallbacks already satisfy the applicable gates; record any evidenced skip. This shortens scheduling only: it does not waive required reviews, evidence, CI, exact-head checks, or any gate the repository keeps.

## Review obligations by changed claim and risk

See [review-routing.md](review-routing.md#review-obligations-by-changed-claim-and-risk) for the 9-class risk and claim matrix.

### Markdown instruction-only route

See [review-routing.md](review-routing.md#markdown-instruction-only-route).

### Direct static route and evidence applicability

See [review-routing.md](review-routing.md#direct-static-route-and-evidence-applicability).

### Advice applicability

See [review-routing.md](review-routing.md#advice-applicability).

### Reviewer timeout and completion

See [review-recovery.md](review-recovery.md#reviewer-timeout-and-completion).

### Self-review fallback when independent votes cannot be obtained

Missing reviewer votes never stop the work. When every seat in the order of attempts has a receipt or an evidenced skip reason and the route's independent votes are still short, the driver's recorded self review counts for progress in place of the source-review gate: pass every other draft gate, undraft, get CI green and finish every other obligation, but withhold final approval and do not merge on it. See [review-recovery.md](review-recovery.md#self-review-fallback-when-independent-votes-cannot-be-obtained).

## Compact risk-based route

See [review-routing.md](review-routing.md#compact-risk-based-route).

## Change-impact review and test depth

See [review-routing.md](review-routing.md#change-impact-review-and-test-depth).

## SHA-binding rule (critical — applies to every gate in this chain)

See [review-routing.md](review-routing.md#sha-binding-rule-critical--applies-to-every-gate-in-this-chain).

## Slow CI — never block-wait

See [review-recovery.md](review-recovery.md#slow-ci--never-block-wait).

## CodeRabbit/Bugbot — optional advisory reviewers

See [review-recovery.md](review-recovery.md#coderabbitbugbot--optional-advisory-reviewers).

## Visible six-stage workflow (repository opt-in)

Only for a repository that explicitly adopts it, load the stage-specific rules in [six-stage.md](six-stage.md): specification placement, stage titles/labels (`stage:0-spec` to `stage:5-final-approval`), and Stage 5 closing validation.

## Review records in the PR description

See [review-records.md](review-records.md) for PR description review ledgers and observational Scratch telemetry. For every PR, also load [evidence publication](six-stage.md#evidence-attached-to-every-stage-exit), including applicable inline media, receipt indexing and route exemptions; that shared section does not require adopting the six-stage presentation workflow.

## Proportional exceptions and fast paths

See [exceptions.md](exceptions.md) for trivial-change, one-liner fast path, and documentation allowlist rules.

### Documentation-only exceptions

For a diff that may be documentation-only, see [exceptions.md](exceptions.md#documentation-only-ci-exception): it owns the CI exception and the narrow `/er` allowlist. Use its existing [canonical changed-path helper](scripts/pr-base-changed-paths.sh) rather than by eye.
