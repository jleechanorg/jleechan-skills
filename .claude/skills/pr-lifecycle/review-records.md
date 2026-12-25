# Review records in the PR description

On-demand part of [pr-lifecycle](SKILL.md): load it whenever a review runs, obligations are updated, or the PR body's evidence marker or review records change.

## One current PR and task record

The obligation ledger and execution fields constitute the single current PR/task record in the PR description or task context. They track candidate obligations, execution ownership, and asynchronous resumption in one authoritative place. Observational stats JSON is a derived sidecar, never another authority or state controller.

### Unified obligation and review ledger

Maintain a structured obligation ledger in the PR description under `## Review Ledger`:

| Obligation | Required by | Status | Receipt | Candidate applicability |
|---|---|---|---|---|
| Source review quorum | Selected route | PASS / OPEN | <Reviewer receipt URL or ID> | Valid / affected / unknown (<rationale>) |
| Evidence review (/er) | Selected route | PASS / NOT REQUIRED | <Receipt URL or exemption> | Current candidate / Reason |
| Visual approval | Changed claims | PASS / NOT REQUIRED | VISUAL APPROVED at <40-char-sha> | Rendered frames inspected / Reason |
| CI and conflicts | Repository policy | PASS / OPEN | Live check run results | Current candidate |
| Closing coverage | Final phase | See linked closeout status | Candidate closeout task record | Current candidate |

For every review type that runs, including `/es`, `/er`, `/advice`, `/cs`, other named lanes and native reviews, record in the PR body the exact reviewed SHA, review type/phase, verdict or status, timestamp, and reviewer/coverage. Document reviews also retain document hashes; their context SHA does not turn document approval into code approval. Source approval covers its reviewed scope. Before repeating additional runtime or measurement claims in closure, inspect their cited artifacts under the applicable evidence contract; otherwise mark them unverified. At each unfinished (`OPEN` or `PENDING`) obligation in the ledger, explicitly expose `owner`, `next_action`, and the actual resumption handle (`job_handle` + `wake_condition`), retaining candidate/claim applicability and recorded clocks. `job_handle` is required when the obligation is asynchronous; for synchronous or not-yet-started obligations, record `job_handle: N/A` while retaining a required `owner`, specific `next_action`, and genuine `wake_condition`. An unfinished obligation must never remain a bare unresolved status without an accountable owner, specific next action, and verified resumption handle.

### Final closeout record

Before freezing the PR body for the cold final review, link the stable,
durable task record for this candidate from the closing row in the PR ledger.
For this obligation only, the linked record is the authoritative live ledger
and execution row, not an extra controller. The frozen PR row is a pointer,
not a stored PASS or OPEN status. The owner and authorized closeout runner
must be able to resolve the pointer and verify its contents; if no such
durable record is available, keep the closing gate open.

Record the candidate, governed obligation, owner, actual invocation/job handle,
next action, wake condition, timestamps, prompt/packet hashes, attributable
receipt ID, terminal status and applicability. Append dated dispatch, status
and applicability events and eligible same-candidate CI reruns here. Link or
record their receipts. This operational history is outside the frozen body
digest; changes to substantive claims, governed obligations, the frozen
packet or actual approval provenance still follow the stamp invalidation rules.
After final review, put only the exact attributed receipt and generated
status in the designated PR-body blocks. The PR and linked record never
treat a presentation status as proof of passing the live gates.

### Execution record

Track the active execution state in the PR description or task context. Every unfinished obligation (`OPEN` or `PENDING`) maps directly to an active execution record exposing `owner`, `next_action`, and the actual resumption handle (`job_handle` + `wake_condition`), retaining candidate/claim applicability:

```text
accepted_at: <UTC time the /prw task was accepted, captured at start; UNKNOWN if not observed (null in run.stats.json); kept on resume; never PR creation time>
endpoint: FINAL_READY
merge_authorization: <authorized (quoted source: operator statement, standing approval or size tier; timestamp) | not authorized | not asked; set at preflight, updated on new authority or changed conditions, populated if absent and revalidated at the exact head before merge>
candidate: <head-SHA>
next_action: <specific unmet obligation>
owner: <driver or lane executing the current action>
subagent: <named PR-specific execution subagent>
subagent_status: <assigned | started | returned | exited | blocked | waiting_dependency | waiting_capacity>
subagent_goal: <PR-specific task assignment and primary obligation; not a native session goal>
subagent_started_at: <UTC time of first observed scoped action or verified live job; UNKNOWN until then>
job_handle: <actual handle when asynchronous, or N/A when synchronous/not-yet-started>
wake_condition: <verified callback / poll / resume mechanism>
blocker: <only if no executable authorized action remains>
bead: <task ID>
next_owner: <one owner of next_action, default driver>
check_owner: <who will inspect the result, default driver>
next_check_at: <exact UTC timestamp within the deadline>
check_proof: <verified check handle for this target, owner and time>
```

At intake or resume, use `br` to match the task and repository, not just the
branch or PR. Create a Bead only if missing. Bind the branch and later the PR
number to that same Bead. Keep distinct tasks on a shared PR separate.
Write and read back the target, head, endpoint, next action and check-in fields.
Refresh on head changes, handoffs, waits and results. Keep private handles out
of public PRs. If `br` is unavailable, disclose it, keep the record in context,
check directly and reconcile the Bead when available.

Verify a live scheduler entry or callback covering the check. Otherwise stay
in session with an active timed wait on the source. A dispatch, job ID or
written reminder alone cannot resume work. Verify the check transfers with
ownership. On completion, stop or deadline, keep the Bead ID and mark
`check_owner`, `next_check_at` and `check_proof` as `N/A`. Record endpoint
proof or the actual stop, blocker and resumption condition.

### Per-PR ownership and independent intake

Intake means adding another independent PR or obligation to the persistent
driver's session. Keep it parallel across PRs. For each accepted PR, create a
named subagent assignment, one primary ledger obligation, and a current
execution record. The driver owns the single native session goal under the manager's start
contract. Keep one writer per branch and retain independent review roles. Each PR-specific objective is written in its worker task brief and
execution record, not as a separate native session goal.

Do not serialize independent PR intake behind another subagent's observed
start. Before moving work forward, make the current PR's state and next owner
explicit in its record. One of the following must be observed:

- **Executing:** A task-scoped action or verified live job has started against
  the candidate SHA. Record its actual owner, specific next action, and job
  handle. The driver may execute a bounded action directly. Record the driver as owner and the observed start in
  next_substantive_action_started_at, then continue independent intake.
- **Verified asynchronous wait:** Name the owner performing the device,
  dependency, or other asynchronous job, its actual result handle, verified
  callback/poll/resume event, and who will pick up the result. The PR-specific
  subagent owns pickup while it remains active. If that worker exits or is
  blocked, the persistent driver owns pickup and recovery until a confirmed
  handoff to another worker. For a device-only claim, the named device operator
  keeps the physical action and proof; the assigned PR worker picks up the
  receipt when it arrives. Do not invent a concurrent support task. A
  task-scoped live job performing the primary obligation is execution. A
  queued/running external job with a real result handle, named result owner,
  and verified wake is a wait and does not claim substantive PR follow-up has
  started. This verified wait permits independent PR intake.
- **Waiting for capacity:** Use this only when the action's task-specific host
  admission rule is unmet. Measure the current and alternate hosts, prefer the
  current host when eligible, and use /lm or /mac-mirror for portable work in
  the direction that reaches an eligible host. Record measured capacity and
  an actual recheck handle and due time. Keep the driver responsible and
  continue independent intake.
- **Worker blocked:** If dispatch, authentication, or execution fails, record
  the observed failure, set subagent_status to blocked, and keep the driver as
  owner of the recovery action. Inspect output and side effects; check an
  eligible alternate host; use the existing safe-retry limit. A direct
  driver-owned action is recorded as execution. Otherwise record the exact
  blocker, owner, next action, and real resumption trigger. Do not relabel
  worker failure as capacity wait or leave an acknowledgment as a start.
  Continue independent PR intake while the driver owns recovery.

An open PR with no observed execution, verified dependency/device wait, measured
capacity wait, or specific driver-owned recovery is an uncovered actionable
obligation. The driver starts or safely reassigns it without blocking unrelated
PRs. At each check, missed wake, partial return or worker exit, inspect the
actual output and side effects before recovery or reassignment. Record the
result and verify the next check while work remains active. The retry limit
and uncertain-mutation rules in the
[PR workflow manager](../pr-workflow-manager/SKILL.md#terminal-goal-and-entry-contract)
remain in force.

**Blocking dependency PR ownership:** When progress depends on a blocking dependency PR, the executing agent/driver must retain ownership of the blocking dependency through its required endpoint or verify an accepted handoff to a confirmed executing owner. Merely delivering a handoff message or task note does not relieve ownership or unblock the parent; delivery alone is not enough, and the parent blocker remains preserved until the dependency reaches its verified endpoint or active handoff acceptance is proven.
## Observational Scratch runtime telemetry (`run.stats.json`)

Observational Scratch runtime telemetry (`run.stats.json`) is an optional derived sidecar for non-enforcing metrics, never a competing authority, schema enforcement, or second ledger. The executing agent/driver produces this telemetry optionally from already-fetched candidate, gate, or job events without making new model/tool calls, and human audit is the consumer for offline review without blocking gates or stage transitions. To capture execution telemetry without cluttering the repository or git history, write a tiny observational runtime snapshot to the host Scratch space (resolved dynamically via `~/.claude/skills/scratch-space/scripts/scratch-dir.sh [subpath]` or `diskm scratch-new`, falling back to `/tmp` only when unconfigured):

- **Producer and consumer roles:** The executing driver is the producer, updating fields optionally from already-fetched event data (no new model calls, scripts, or duplicate ledger); human audit is the consumer for non-blocking offline inspection (no schema enforcement or gating).
- **Non-enforcement invariant:** Stats are strictly observational. They cannot delay gates, block stage transitions, or become gating criteria.
- **Integrity invariant:** Unknown values MUST be `null`. Never fabricate cost, idle time, or token estimates.
- **Safety invariant:** Never include credentials, tokens, secrets, or private personal messages. Never write runtime telemetry into the repository tree or `$HOME`.
- **Event-driven update:** Update only on actual candidate, gate, or job events using already-fetched data.

Structure of `run.stats.json`:
```json
{
  "endpoint": "FINAL_READY",
  "candidate_sha": "<40-char-sha>",
  "timestamps": {
    "accepted_at": "<ISO-timestamp-or-null>",
    "created_at": "<ISO-timestamp-or-null>",
    "pushed_at": "<ISO-timestamp-or-null>",
    "evidence_ready_at": "<ISO-timestamp-or-null>",
    "review_requested_at": "<ISO-timestamp-or-null>",
    "actual_review_started_at": "<ISO-timestamp-or-null>",
    "review_return_at": "<ISO-timestamp-or-null>",
    "next_substantive_action_started_at": "<ISO-timestamp-or-null>",
    "green_at": "<ISO-timestamp-or-null>",
    "authority_ready_at": "<ISO-timestamp-or-null>",
    "merged_at": "<ISO-timestamp-or-null>"
  },
  "rounds": [
    {
      "round": 1,
      "candidate_sha": "<40-char-sha>",
      "evidence_ready_at": "<ISO-timestamp-or-null>",
      "review_requested_at": "<ISO-timestamp-or-null>",
      "actual_review_started_at": "<ISO-timestamp-or-null>",
      "review_return_at": "<ISO-timestamp-or-null>",
      "next_substantive_action_started_at": "<ISO-timestamp-or-null>"
    }
  ],
  "model_usage": {
    "cached_input_tokens": null,
    "uncached_input_tokens": null,
    "output_tokens": null,
    "reasoning_tokens_subset": null
  }
}
```

Top-level `timestamps` records the current candidate round while `rounds[]` preserves per-round history across review iterations.

### Derived Scratch metrics

Canonical measurement definitions, time semantics (active wall union vs. agent effort sum, residual != waste), and human interaction episode contracts are owned by [.claude/skills/pr-efficiency-audit/SKILL.md](../pr-efficiency-audit/SKILL.md).

Extend existing PR/task and attempt receipts, retaining original clocks, candidate/claim applicability and owner. Derive Scratch metrics from them; no second authoritative ledger or new enforcement gate:

| Metric | Definition |
|---|---|
| PR lead time | `merged_at` minus `created_at` |
| Pre-publication time | PR `created_at` minus task `accepted_at` |
| Task-to-merge | `merged_at` minus task `accepted_at`; exposes delays hidden by late PR creation |
| Evidence dispatch delay | `review_requested_at` minus `evidence_ready_at` |
| Reviewer pickup delay | `actual_review_started_at` minus `review_requested_at` |
| Review execution time | `review_return_at` minus `actual_review_started_at` |
| Driver response delay | `next_substantive_action_started_at` minus `review_return_at` |
| Authorized closeout delay | `merged_at` minus `authority_ready_at` |
| Eligible unattended interval | Observed interval with an executable authorized action, no executing owner/job and no legitimate hold; otherwise UNKNOWN or an identified waiting category |

### Optional Transition Receipts

At already-observed transitions (e.g. evidence ready, review requested, review started, review returned, next action initiated), execution environments or drivers may optionally record minimal transition receipt objects into local telemetry (`run.stats.json` or scratch event streams) without adding any new required gate, background scorer, heartbeat daemon, or state controller:

```json
{
  "event_id": "<uuid-or-unique-str>",
  "origin": "<host-or-cli>",
  "occurred_at": "<ISO-8601-timestamp>",
  "observed_at": "<ISO-8601-timestamp>",
  "pr_id": "<org/repo#number>",
  "candidate_sha": "<40-char-sha>",
  "attempt_number": 1,
  "owner": "<owner-or-job>",
  "event_type": "<evidence_ready | review_requested | actual_review_started | review_return | worker_acknowledged | worker_started | worker_returned | wake_fired | next_action_started>"
}
```

Existing PR description ledgers and attempt receipts remain the single authoritative record; optional transition receipts are strictly observational projections used for offline dashboard aggregation.

### Optional PRW measurement feed

During a configured PRW measurement, the active owner may append one observed transition per JSON line to PRW_METRICS_RECEIPTS_DIR/transition-events.jsonl. This uses the existing receipts directory; it adds no runner, service, hook, or PR gate. For the dashboard pairing, include event_id, event_type, occurred_at, observed_at, pr_id, candidate_sha, and attempt_number. Other optional receipt fields are not required by this metric.

For the optional ownership and pickup pilot, emit the v1 fields and state-specific proof in [PR ownership transition observations](../../../docs/specs/prw-ownership-observations.md). Legacy seven-field records remain valid for existing handoff metrics and do not establish ownership coverage.

- occurred_at is the event clock used for duration; observed_at records when the receipt was captured and is audit metadata only.
- Record actual_review_started only when substantive inspection is observed to begin. A request, assignment, acknowledgment, or status message is not an actual review start.
- Record review return, wake firing, and next-action start separately. Result-to-pickup is next_substantive_action_started_at minus review_return_at; wake-to-action is next_substantive_action_started_at minus wake_fired event's occurred_at. If the action has not started by the observation cutoff, report each elapsed clock as open/right-censored. A callback or poll firing neither closes nor resets the result-to-pickup clock. Record worker acknowledgment separately from worker start.
- The dashboard pairs records only when PR, candidate SHA, and attempt number match exactly. Missing endpoints, malformed receipts, and unmatched records remain UNKNOWN.
- Receipt recording and reading are optional and non-blocking. A missing/unreadable receipt feed never delays, rejects, or blocks authorized PR work.

### Evidence readiness, censoring, and waiting rules

- **Evidence readiness**: Required proof is complete, readable, and available to the reviewer at its recorded candidate SHA.
- **Actual review start**: An acknowledged message is not actual review start; `actual_review_started_at` records when the reviewer actually initiates substantive inspection.
- **Authority readiness**: Explicitly define `authority_ready_at` as the timestamp when all readiness obligations (`FINAL_READY`) and merge authority are simultaneously satisfied (or `null` when either is incomplete), so `Authorized closeout delay` (`merged_at` minus `authority_ready_at`) is directly derivable from the schema.
- **Interval censoring on invalidation**: If the inspected head/base delta invalidates proof before pickup (for example by changing a covered claim, assertion, or evidence driver), close/censor that interval with the explicit reason rather than counting the whole period as reviewer neglect. SHA movement alone does not invalidate proof; apply the [SHA-binding rule](review-routing.md#sha-binding-rule-critical--applies-to-every-gate-in-this-chain).
- **Waiting category separation**: Treat active execution, CI/provider waits, explicit user holds, authority waits, and unknown periods separately.
- **No inferred idleness from quiet periods**: Never infer uninterrupted idleness from missing GitHub writes (e.g. periods without comment or push events).

## Publication and receipt integrity

Record the [audited source substitution and attributed closing stamp](final-approval.md) in this ledger and its linked final closeout record. Preserve each external attempt and its disposition, the frozen packet, and current publication readback. An author-edited verdict does not count.

For every PR, apply the shared [evidence publication contract](six-stage.md#evidence-attached-to-every-stage-exit) for artifact URLs, the route-appropriate evidence index, applicable inline media, access verification and publication readback. Its route exemptions remain intact. Stage-specific exit records apply only when the repository opts into that workflow; generic PRs record their applicable obligation or phase without adopting stage titles or labels.

Technical attempt receipts capture dispatch prompt/hash and completion timestamps promptly at attempt completion (preserving original clocks separate from later publication), and optional telemetry (`run.stats.json`) or non-blocking bookkeeping never delays an authorized merge once required pre-merge receipts and checks are verified. Outside the canonical Markdown instruction-only route, the compact route and the one-liner fast path (in [exceptions.md](exceptions.md#proportional-exceptions-and-fast-paths)), publish each completed review's sanitized receipt as a gist within the approved disclosure scope, and keep one current marker in the PR body for evidence-gate compatibility: `**Evidence**: <gist-url> (head <sha>)`, pointing to the authorized sanitized evidence-review receipt for current applicability. Compact PRs use the outcome/checks/SHA/limitations/reviewer summary, linking an artifact only when needed to substantiate the claim; the one-liner fast-path `/es` record uses its before/after section. Update only that index; keep the historical ledger, receipt URLs and original capture SHAs. That receipt holds each reviewer's full output and the evidence it inspected (sanitized files or retrievable links). Underlying raw artifacts may stay private. Missing publication authority or an inaccessible required receipt leaves the marker incomplete; never fabricate its URL.

A gist is link-accessible, not private storage: omit credentials, private source, personal communications and sensitive artifacts unless separately authorized. Verify the gist URL and intended reviewer access before calling publication complete. If tools or permissions prevent publishing a required receipt, record `PUBLICATION BLOCKED` with the exact reason and local receipt location; never invent a gist URL or passing verdict, and do not claim the record complete.

Keep `PENDING`, `UNAVAILABLE`, `FAILED` and `SUPERSEDED` results visible alongside approvals. Read the current body before updating it. The idempotency key is review type + phase + reviewed SHA + receipt identity: append a record only when the key or status is new, and treat a retry with unchanged key and status as a no-op. A status transition (including PENDING to PASS with the same receipt) or an applicability change appends a dated superseding event identifying its prior record, without erasing history. Preserve prior rounds and visual tables. For a moved head, add a current-applicability review and keep the original tested SHA and capture link instead of rewriting historical receipts. Read back the PR body after each update; an uncertain write needs readback before retrying. Record optional or skipped reviews honestly, without fabricated gists.
