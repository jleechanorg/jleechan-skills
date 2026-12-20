---
name: jleechanclaw-eloop
description: Review dropped Slack threads, prepare owner handoffs, check service health and propose work items. Process at most 50 items, newest first.
type: skill
---

# jleechanclaw Custom Eloop

**Canonical paths:** repository `skills/jleechanclaw-eloop.md` (this file); after `scripts/bootstrap.sh`, also `~/.hermes/skills/jleechanclaw-eloop.md` (symlink). Claude Code entry: `.claude/skills/jleechanclaw-eloop/SKILL.md` (pointer to this file).

## Purpose

For each backlog review cycle:

1. **Review the dropped-thread backlog** — identify unanswered requests and prepare handoffs, newest first, up to 50 total.
2. **Check service health** and record necessary repairs.
3. **Propose new work items** — create beads for patterns observed

## State file

Persist loop state at `~/.hermes/workspace/claw-backlog-progress.json`:

```json
{
  "pending": {},
  "dispatched": {"<thread_ts>": "<bead_id>"},
  "abandoned": ["<thread_ts>"],
  "processedCount": 0,
  "lastRunAt": "<ISO timestamp>"
}
```

Load this file at the start of each cycle. Create it if missing.

## Phase 1: Load state + check completion

```bash
STATE_FILE="$HOME/.hermes/workspace/claw-backlog-progress.json"
python3 -c "
import json, os
state = {'pending': {}, 'dispatched': {}, 'abandoned': [], 'processedCount': 0, 'lastRunAt': ''}
if os.path.exists('$STATE_FILE'):
    state.update(json.load(open('$STATE_FILE')))
# Persist so Phase 6 can load even on first run
with open('$STATE_FILE', 'w') as f:
    json.dump(state, f)
print(json.dumps(state))
"
```

For each `<thread_ts>` in `dispatched`, check if its bead is closed/abandoned:
- `br show <bead_id>` — if status is `closed` or `abandoned`:
  1. Increment processedCount (it has been processed)
  2. Remove from `dispatched` dict
  3. Save updated state immediately:
  ```bash
  python3 -c "
  import json, subprocess
  state = json.load(open('$STATE_FILE'))
  to_remove = []
  for ts, bead_id in state['dispatched'].items():
      result = subprocess.run(['br', 'show', bead_id], capture_output=True, text=True)
      status = result.stdout.lower()
      if 'closed' in status or 'abandoned' in status:
          state['processedCount'] = state.get('processedCount', 0) + 1
          to_remove.append(ts)
  for ts in to_remove:
      del state['dispatched'][ts]
  with open('$STATE_FILE', 'w') as f:
      json.dump(state, f)
  print(json.dumps(state))
  "
  ```

## Phase 2: Find dropped Slack threads

Search the hermes Slack channels for threads that Jeffrey or other humans posted but that received NO reply from the Hermes bot. These are "dropped threads."

**Channels to search** (in priority order, newest first within each):
1. `C0AJ3SD5C79` — hermes design/ops channel (primary)
2. `C0AKALZ4CKW` — #ai-slack-test (hermes bot IS present here — check for its replies)
3. `C09GRLXF9GR` — #all-$USER-ai (hermes bot is NOT in this channel — skip bot-reply check; threads here are informational only)

**Method**: Use `mcp__slack__conversations_history` on each channel. For each thread:
- Get messages in the thread: `mcp__slack__conversations_replies`
- A thread is "dropped" if: started by $USER (human, not bot), and NO reply from the Hermes bot user (`$HERMES_BOT_USER_ID`) exists in the thread

**Filter out**:
- Threads older than 30 days
- Threads already in `dispatched` or `abandoned`
- Threads that appear to be bot-generated (starts with "[AI Terminal:", "[agento]", etc.)
- Threads already answered (has hermes bot reply)

**Sort**: Newest `ts` first (reverse chronological)

**Limit**: Stop collecting when total would exceed 50 items.

## Phase 3: Prepare backlog handoffs

For each dropped thread (newest first, stopping at `processedCount >= 50`):

1. **Read the thread content** to understand what Jeffrey was asking
2. **Classify**:
   - If it is a task or request, prepare a bead and a brief for the existing owner. Reuse the bead for a pending thread.
   - If it's a question/comment with no clear work → mark `abandoned` with reason
   - If independently handled by another PR or bead (excluding this thread’s pending handoff) → mark `abandoned` with reference

3. **Prepare the handoff**: Reuse the thread’s pending bead before checking for unrelated existing work. Only create a bead when no association exists.
   For a new request, use `br create --silent "Process dropped thread: <summary>" --type task --priority 2` and record the returned ID. Save the thread-to-bead association in `pending` before handing off. On retry, reuse that ID. A pending bead does not establish completion.

   Prepare a scoped brief with `dispatch-task` for the existing authorized owner. If no execution route is available, report the gap. Do not launch, steer or replace a worker.

4. **Update state only after confirmed pickup**. Leave an unclaimed thread pending.
   Move the thread and bead ID from `pending` to `dispatched` in one state-file update. Count the thread once on closure in Phase 1. Neither preparation nor pickup increments `processedCount`.

## Phase 4: Fix hermes issues

After reviewing threads, run a quick health check:

```bash
bash ~/.hermes/scripts/staging-canary.sh --port 8644; RC=$?
if [[ "$RC" -ne 0 ]]; then
  echo "STAGING CANARY FAILED (rc=$RC)"
  # Record the failure for the existing service owner.
fi
```

If any check FAILS:
- Log the failure
- Distinguish authorized configuration changes from code work that requires a handoff.
- For config issues: fix via `config.yaml` surgical edit
- For code issues, include the diagnostic output and requested repair in the owner brief.

**Common hermes issues to check proactively**:
- Multiple gateway processes: `pgrep -x hermes gateway | wc -l != 1`
- Stale session locks: check `~/.hermes_prod/agents/main/sessions/*.lock`
- WS pong failures in logs: `tail -5 ~/.hermes_prod/logs/gateway.err.log | grep pong`
- Session lock silent failure: `tail -5 ~/.hermes_prod/logs/gateway.err.log | grep "session file locked"`

## Phase 5: Propose new work items

After the main dispatch loop, scan for patterns and create new beads:

1. **Recurring hermes failures** (2+ in logs today): Create a bead for systemic fix
2. **Stale PRs** (open > 3 days, no CI activity): Create a bead to investigate and close
3. **Outdated docs** (if `docs/context/SYSTEM_SNAPSHOT.md` is > 7 days old): Create a bead to refresh
4. **Unanswered MCP mail** (from `memory/mcp-mail-ack-log.md` entries with `action_needed=yes` > 24h old): Create beads

Use `br create "..." --type task --priority 2` for each. Don't create duplicates — check `br list --status open` first and grep for a unique keyword from the proposed title.

## Phase 6: Update state and recap

```bash
STATE_FILE="$HOME/.hermes/workspace/claw-backlog-progress.json"
python3 -c "
import json, datetime
state = json.load(open('$STATE_FILE'))
state['lastRunAt'] = datetime.datetime.utcnow().isoformat() + 'Z'
with open('$STATE_FILE', 'w') as f:
    json.dump(state, f, indent=2)
"
```

Post a brief recap to MCP mail:
```
subject: "eloop cycle: <N> dispatched, <M> remaining, <K> fixes"
body: summary of what was dispatched, what issues found, what beads created
```

## Loop termination

Stop the loop without changing the recorded completion count when:
- `processedCount >= 50`
- No more dropped threads found across all channels
- All channels return empty results 3 cycles in a row

When terminated, post to MCP mail: `"Backlog eloop complete: processed <N> items, <M> in PR, <K> abandoned"`
