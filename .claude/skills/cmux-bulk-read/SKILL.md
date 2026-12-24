---
name: cmux-bulk-read
description: "Audit cmux surfaces without steering. Resolve scope from sidebar indices, collect a readonly two-sample capture, assess full buffers in parallel, deduplicate ownership and report proposed actions. Use for fleet reviews or when the operator has not authorized touching active lanes. For steering use cmux-bulk-steer."
---

# cmux-bulk-read

Resolve scope, capture, assess and report. Send nothing to the terminals.

## Read-only boundary

Read only inventory, processes, session history, the clock, Git status
and history, PR and CI evidence, and private capture files. Write only
the private audit artifacts. For screen reads use only
`cmux capture-pane --workspace <ws> --surface <sf> --scrollback --lines <n>`.

Never send input, move focus, reorder, create or close surfaces, terminate
processes or change a worktree or remote during an audit.

## Step 0 — Resolve the requested scope

Use `cmux workspace list --json`. Resolve each name uniquely. Stop on
ambiguity. Above and below use smaller and larger sidebar `index` values.
For pinned selections confirm `pinned`. Echo the resolved titles and save
the refs one per line in `scope.txt` in the private capture directory.
The collector inventories the fleet. Filter its rows to those workspace
refs before reading or assigning any terminal history.

## Step 1 — Capture two samples

Use the [collector](../cmux-bulk-steer/scripts/scan.py) in a fresh private
directory under the host's scratch policy. Set OUT_DIR to that directory,
SCAN to the installed collector path and GH_REPO to the primary owner/repo.

```bash
python3 "${SCAN:?}" --out-dir "${OUT_DIR:?}/first" --readonly >/dev/null &&
sleep 20 &&
GH_REPO="${GH_REPO:?}" python3 "$SCAN" --out-dir "$OUT_DIR" --readonly --with-gh >/dev/null
```

Suppress the collector's unfiltered terminal previews. Check the command
chain succeeded and both manifests record `mode=readonly`. If the second
manifest lacks `gh_prs_file`, check repository context and API availability.
Repeat after recovery. Until then report ownership as unverified.
Check each additional repository separately before declaring ownership.
For each assessment pass on the exact scope and read-only rules, the
original goals, full-read requirements, labels and report fields below.

Compare matching in-scope `ws_*_sf_*.txt` files. Record changed and closed surfaces
in `working_surfaces.txt` and `closed_surfaces.txt`. Confirm disappearance
against inventory. A missing sample alone means UNVERIFIED. A changed
screen means WORKING. Exclude closed surfaces.

If the collector omitted history, recapture both full samples 20–30 seconds
apart with `capture-pane` at the deepest available scrollback. Never shorten
a previous capture. If history is still incomplete, mark it UNVERIFIED.
For alternate-screen pi, verify the session identity and read its complete
matching transcript at each sample. A pane alone cannot recover missing
transcript history. Mark unreadable or ambiguous surfaces UNVERIFIED.
Report surface, word and line counts.

## Step 2 — Assess all captured work

Split by line count across up to ten disjoint subagents within resource
limits. Give large surfaces their own shard. Start independent shards
together. Pass each the full read-only boundary and checks below. Read
every file from line 1 through EOF in slices of at most 800 lines, including
the pi transcript and current pane. Record lines read and total lines.
Never infer state from keywords. Verify the CLI before interpreting a prompt.

### Original-Goal Completion & Cleared-Blocker Gate

Before IDLE_COMPLETE or PARKED_OPERATOR, check all four items.

1. Map every original user goal to WIP, MET, UNFINISHED_LLM or BLOCKED_HUMAN.
   Verify delivery rather than relying on the last turn.
2. Check sibling PRs including drafts, worktree status and unpushed commits.
   Attribute dirty files to their owner before recommending work.
3. Check each prerequisite, quota and CI blocker again. Resume recommendations
   should reflect what cleared since the last report.
4. Identify unnecessary permission questions about authorized routine steps.

### Resolvability triage

Classify each blocker separately. For LLM, name the usable tool and next
action. For HUMAN, cite the actual approval, spend, credential, destructive
or product decision and why only the operator can resolve it. For NOBODY,
identify the external limit and reset time. Inspect failing job logs,
current head, diff size and policy before escalating. Report independent
work even when a human decision remains.

### The three idle-gate checks

Identical screens alone do not establish idleness. Require all three.

1. No user input, tool calls or agent activity after the footer.
2. No growing progress timer or matching session transcript.
3. Measured CPU of 0.0 with an available CPU source.

Missing data means UNVERIFIED. Corroborate with an independent source.
Use [current quota evidence](../cmux-bulk-steer/SKILL.md#stale-footer-rule).
Keep a changing screen WORKING. Flag review churn only under the
[three review conditions](../cmux-bulk-steer/SKILL.md#endless-review-loop--a-live-timer-is-not-progress).

### Findings and ownership

- IDLE_NEEDS_STEER means authorized unfinished work remains.
- IDLE_COMPLETE requires all goals met, a clean tree and no open siblings.
- PARKED_OPERATOR means only a genuine human decision remains.
- DIALOG_BLOCKED indicates a waiting menu. MALFORMED_TOOL_CALL means
  the agent printed an unexecuted call and stalled.
- QUOTA_BLOCKED needs a current verified provider wall. SHELL means
  the session exited to a shell.
- WEDGED_PROCESS requires process evidence. STOOD_DOWN_DUPLICATE needs
  a verified alternative owner. Both are independent of idle checks.

Reconcile all shards by repo, PR, branch and worktree. Verify live head,
state, mergeability and checks for each PR. Distinguish related work from
duplicate writers. Include the original-goal ledger, last substantive
activity and up to three short, safe quotes with line numbers per surface.

## Step 3 — Report findings only

Group findings in narrow cards headed by workspace and surface name.
Aim for 65 characters per line. Include task, class, evidence, reason
and proposed action or none. Identify the verified owner of duplicates.
Report scope, titles, scale, shard count, capture directory and audit mode.

For later steering, obtain fresh authorization and repeat capture.
No action follows from this report alone.
