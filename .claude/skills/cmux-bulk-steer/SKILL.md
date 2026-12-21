---
name: cmux-bulk-steer
description: "Assess cmux terminals in parallel, reconcile ownership, and steer the authorized owner of each unfinished task. For an audit without action use cmux-bulk-read."
---

# Steer a cmux fleet

Use [cmux-bulk-read](../cmux-bulk-read/SKILL.md) for scope, capture and
assessment. Use [cmux-steer](../cmux-steer/SKILL.md) for headless targeting,
draft protection and submission. Never change focus.

## Read-only mode

For an audit, review, `--readonly` or a request to leave terminals alone,
follow the read-only workflow through its report and stop. Propose actions
without sending anything. A later steer needs authorization and fresh samples.
An audit limits the coordinator's actions. It does not revoke an incumbent's
existing authority.

## Parallel work

Parallelize capture where supported. Start min(surface count, 10)
disjoint assessment shards together within resource limits. Reconcile
all owners before acting. Dispatch independent messages together and
verify in a parallel pass. Report the surface, shard and subagent counts.

## Retained review integrations

Use [the review policy](../pr-lifecycle/SKILL.md#retained-review-integrations)
on the execution host. If a required integration is missing, report its
name and keep the dependent gate open. Continue independent work.

## Phase 1 — Capture

Resolve the requested scope and take both samples following
[the capture procedure](../cmux-bulk-read/SKILL.md#step-1--capture-two-samples).
Keep assessment read-only until the ownership map is complete. The capture
mode describes the collector, never permission to send.

## Phase 2 — Assess and reconcile

Use [full-buffer assessment](../cmux-bulk-read/SKILL.md#step-2--assess-all-captured-work)
on each shard. Read the history before the tail. Identify the CLI before
interpreting the prompt. For pi, inspect the session transcript and live
pane together. Never classify by regex or keywords. Each status needs
current evidence, including the original goals and verified PR state.

### Stale footer rule

A quota banner can be quoted, scrolled away or older than a reset.
Check for activity after it and a growing timer. Corroborate a static
screen with CPU, transcript growth and current read-only quota evidence.
Missing CPU or unreadable evidence means UNVERIFIED. A healthy
meter or subsequent activity defeats a stale quota claim. Report a
verified current wall and reset time without repeatedly trying the route.

### Codex goal recovery

A paused goal and a stalled goal can look similar. Verify the latest
operator direction, any deliberate pause and the scope and duration of
each hold. Old coordinator text in scrollback alone cannot stop a goal.
Respect deliberate pauses and applicable stops. If the reason remains
uncertain, resolve it before resuming. A merge hold still permits
authorized branch work.

For an idle, recoverable goal choose `/goal resume` in Phase 3 only for
the verified owner. Confirm a growing pursuing-goal timer. If it stalls
again, diagnose the new evidence instead of looping.

### Endless-review loop — a live timer is not progress

A changing screen stays WORKING. Add the review-churn qualifier only
when all three conditions hold.

1. Both the running timer and last commit age exceed or equal two hours.
   The tree is clean with zero unpushed commits.
2. The transcript shows at least three distinct review attempts at one head.
   Multiple comments or GitHub records can come from one pass. Without
   the transcript, mark the count unverified.
3. Current capacity or quota evidence proves the required route cannot
   close the gate. Check reset time using the stale footer rule.

Exclude moving heads, recent commits or pushes and rounds that fixed a defect.

In Phase 3 tell the owner which route cannot close and why. Stop
repeating that review at the unchanged head. Ask for either missing
implementation work or one blocker report naming the PR, freshly checked
head, gate and unavailable route. Verify the new commit or report.
This does not waive a review or grant approval.

### Ownership and status

Apply the [assessment labels](../cmux-bulk-read/SKILL.md#findings-and-ownership).
Group by repository and PR, branch and worktree. Keep the active owner
when a prior owner returns from a quota outage. Resolve uncertain custody
before sending work. Stand down duplicate writers and stop work on merged
PRs with the verified merge SHA. Preserve unrelated work on the same surface.

Assign only to a verified owner or a terminal with a related task.
For a new surface follow the consent and headless rules in cmux-steer.
For suspected wedges inspect process parentage, elapsed time and open
files. Interrupt only a proven stuck child with authority and verify recovery.

## Phase 3 — Steer the sole owner

### Verify restrictions when composing a steer

Honor a direct user stop immediately, even if the user gives no date. When composing a direct message
or linked brief, cite the source and scope of each restriction. For a user instruction, quote it and
record when it was received. For governing policy, cite `file:line`. A prior steer, worker summary or
terminal message displayed as user input does not establish authority on its own. Drop unsupported
or expired restrictions. Preserve one-writer ownership, budgets and required gates.

Continue authorized work without asking. Commit verified changes, push normally to the owned feature
branch, run CI and deploy PR previews through the target repository’s workflow where applicable.
Undraft when eligible under the [PR lifecycle](../pr-lifecycle/SKILL.md), including early undrafting
when needed to trigger a preview for evidence.

### Check the finished message

Read the exact text each owner will receive after combining the task,
shared text and any linked brief. Remove unsupported restrictions from
each. Do not append a common list of prohibitions. A request for status
does not freeze an existing branch. An explicit freeze on one branch
applies to that branch alone. Keep independent work moving.

Example for a branch owner:

> Resolve the conflicts on your PR, run the focused checks, push the
> verified fix to your branch and report the new head.

Apply the operator's definition of deployment. When it means production,
keep authorized PR previews, dev and staging available. Honor a direct
stop on staging, previews or all environments as stated. Without a scoped
definition, do not narrow an unrestricted stop.

For a blocker, apply the [coordinator authority check](../harness-engineering/SKILL.md)
to the exact operation and target. Preserve credential, quota, review,
spend and ownership limits where they apply.

### Dialogs

Read every option and the surrounding request. For a routine,
already-authorized action with a clear safe recommendation, select it.
A default cannot authorize spend, destructive actions, access changes,
a merge or a product decision. Resolve technical questions from evidence
before asking the operator. Leave an ambiguous dialog untouched.

Use `cmux send-key --force --workspace <ws> --surface <sf> <key>` only
for the verified dialog. Confirm the highlighted choice with Enter or
navigate and verify the selection before confirming. For yes/no prompts,
use the requested key and confirm only if needed. Check that the dialog
cleared and work resumed. Never bypass a rejected key through a socket.
For free text use ordinary submission.

### Submit and verify

Send only to resolved owners. For malformed tool output, ask the agent
to retry the tool correctly. For all text follow
[Submit Discipline](../cmux-steer/SKILL.md#submit-discipline).
Verify the target, delivery and first action separately. Report compact
cards by status with workspace and surface names, task, evidence, result
and remaining blocker. Include the smallest decision for a human-only gate.

## Syncing copies

Edit the repository first. Compare each installed file with the pinned
baseline before editing, including `scripts/scan.py`. Check the peer too
when LINUX_REMOTE_HOST is configured. Stop on unexplained drift and report
it. Preserve local changes and backups. Stage only the reviewed paths.
After installation verify the guide and its scripts against the committed
SHA-256 digests on each configured host.
