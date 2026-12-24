---
name: cmux-steer
description: Resolve, inspect, and safely steer named cmux workspaces, tabs, and surfaces.
---

# Steer one cmux terminal

## Headless only

Use the cmux CLI without selecting, focusing, switching or reordering
workspaces or surfaces. Read a terminal only through targeted `capture-pane`.
Never focus it to recover an uncertain read. Creating or closing a workspace
or surface on the live desktop requires operator consent. Always pass
`--focus false` when creating one.

## Resolve the target

Run `cmux tree --all` without a workspace filter. Match a named workspace
before its pane and terminal title. For relative requests, prefer the caller's workspace. Focus
is a discovery fallback, never an implicit destination. Confirm identity
by cwd, branch and conversation. Stop if the target remains ambiguous.

```bash
# For relative targets, check caller first.
WS=$(cmux identify --json | python3 -c '
import sys, json
d = json.load(sys.stdin)
c = d.get("caller") or {}
print(c.get("workspace_ref") or (d.get("focused") or {}).get("workspace_ref") or "")
')

cmux tree --all --workspace "${WS:?verify workspace}"
```

Check the sibling tabs and set SURFACE_REF from the verified tree.
For a named workspace set WS to its resolved ref.

```bash
cmux capture-pane --workspace "${WS:?}" --surface "${SURFACE_REF:?verify terminal}" --scrollback --lines 1500
```

## Verify the current state

Read all available history, then the last 15 lines. Extend the capture
if needed. Use worktree or transcript evidence to corroborate identity.
Mark unreadable history UNVERIFIED. For fleet decisions follow
[bulk assessment](../cmux-bulk-read/SKILL.md).

Before calling an agent idle, stalled or blocked, compare two captures
20–30 seconds apart. A changing screen means WORKING. On a static screen
check activity since the footer, timer growth, CPU and growth of the
matching session transcript, especially for alternate-screen pi. Missing
evidence cannot establish idleness. A quota banner alone proves nothing.

## Submit Discipline

Confirm the target again before typing. Preserve drafts, shell prompts
and unanswered dialogs. Never force ordinary text into them. For an
authorized dialog use the [dialog procedure](../cmux-bulk-steer/SKILL.md#dialogs).
Verify key names with `cmux send-key --help`.

### `cmux send` newline rule

Set WS_REF to the verified workspace. Pass one literal line and submit
with one explicit Enter. Exclude embedded newlines and interpreted key
escapes. They can submit a fragment or leave text in the composer.
For briefs over 200 characters use a private file the owner can read
and send a short pointer. Check permissions in both the brief and pointer.

```bash
cmux send --workspace "${WS_REF:?}" --surface "${SURFACE_REF:?}" -- "${TEXT:?}" &&
cmux send-key --workspace "$WS_REF" --surface "$SURFACE_REF" enter
```

Wait 5–15 seconds and capture the same terminal. An OK response alone
proves only transport acceptance. A queue indicator means queued.
If only your exact unsent text remains, use the
[one-Enter recovery](references/submission-contract.md#bounded-recovery).
Never duplicate a message or submit another person's draft. If routing
is uncertain, report delivery as unverified and keep focus unchanged.

### Echo-back proof

Report workspace and surface by name, time, a safe message excerpt,
the matching response and submission status. Attribute worker statements
to the worker, keeping them separate from operator instructions. Distinguish queued input,
a new turn, the first task-specific action and a completed result.
For goal commands verify the requested goal state too.
