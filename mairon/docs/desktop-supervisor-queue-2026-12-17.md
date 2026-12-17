# Mairon queue: adapt the Duet information layout

## Decision

Keep Mairon's existing supervisor queue and add a read-only list/detail view. Duet's useful pattern is the fast list scan and the record behind each row. Don't copy its implicit Start or a Working label that hides a blocker. Keep chat, review decisions and task execution in their existing routes. No change to destinations, ownership, admission, deployment or release.

## What the queue shows

| Duet pattern | Mairon mapping |
| --- | --- |
| Important / Can wait / Suggested, collapsible with counts | Show priority only when the service supplies it. Otherwise group by actual action: Needs input, Running, Queued, and outcomes. Reserve Suggested and Scheduled for real records with source and scheduling metadata; don't infer either from free text. |
| Source icon, one-line context, status and timestamp | Give each row a destination and, when verified, a lane/worker. Show its current blocker or action, time of the last observation, and freshness. Use typed queue data, never extract policy/state from rendered text. |
| Persistent detail and Open chat | Select by the existing stable job ID. On wide desktop use list/detail; on a narrow layout or iPhone use list-to-detail and Back. If a verified conversation link exists, route to that exact lane/thread, without sending anything. |
| Current step, collapsed earlier steps, next step | Show current status and only version-bound evidence the server supplies. Distinguish a claimed result from verified receipt, and an unstarted next step from an active one. Hide, rather than invent, unsupported timeline steps. |
| Ready for review and user-choice chips | Ready for review needs current evidence at its own head; approval, execution and completion are distinct. Display a recorded decision with target, SHA and time if available. A stale or wrong-head receipt never turns green. |

## Implementation boundaries

The current desktop view reads `/v1/work` through `mairon/desktop/src/main.tsx` and uses `Job` from `src/model.ts`; verified PR review cards are separate. A job already has an ID, host, kind, status, raw payload, update time and optional evidence. The first slice must render these facts and preserve verified-empty, stale and offline behavior. Show every outcome returned by the current supervisor snapshot, newest first. No joining job IDs to cards, bead IDs, PRs, heads, gates or conversations by title/regex. Add a documented typed read model later for any canonical labels, links, blockers, owner, head, gate or step data not present today. Do not present creation/claim/approval controls inside the new list/detail slice. Keep existing New task separate and unchanged.

A later Suggested row may offer **Claim** only after the queue can verify destination health, expected head, scope, current owner/hold, capacity and publisher admission. Selection never starts, approves, deploys, merges or sends work. A row whose data is stale says so even if the last observed result was running or ready for review.

## Assumptions and recommended defaults

- Prefer extending the shipped React queue over a parallel prototype or new service: it preserves the existing fresh/stale behavior and leaves the data authority in one place. A static replica would validate layout only; a full queue backend would delay the first safe slice and invent authority.
- Group by typed current state before adding sorting, filters, customization or priority. Reserve full-text search and stable deep links across native clients for subsequent slices; if a desktop link is added now, bind it to a verified job ID and fall back to a not-found state when missing.
- Report actual supervisor facts, not a fleet-wide claim: chat, beads, cmux, and other lanes are outside the first data source. Keep the current scope note visible.

## Acceptance and sequence

1. In `mairon/desktop/tests/browser_queue.py`, exercise selecting a known job without mutations, preserving its destination, ID and source timestamp, moving between states, narrowing to a single-pane layout, and losing the supervisor connection after initial success. Red is the missing layout/selection, not an unavailable server. Existing empty/queued/new-task tests must still pass.
2. Build the minimal list/detail treatment in `mairon/desktop/src/main.tsx` and queue styles. Keep unsupported evidence, blocker, next-step and review fields out of the first slice. Re-run the same tests plus `npm test`, `npm run build`, and `python -m pytest -q mairon/desktop/test_server.py` from their documented directories.
3. Capture before and after on the same real Mairon desktop server and isolated supervisor transport, with controlled seed data and no live dispatch. Record queue open, row scan/selection, detail/back, then loss of fresh data. Bind video and receipts to their exact SHAs. A browser-intercept fixture remains test evidence, not proof of live backend behavior. Native iPhone behavior is not claimed by desktop evidence.

## Review status

Design input: operator's Duet screenshots and read-only task inspection. Implementation plan checked for RED before code, GREEN after the minimal change, and regression/evidence checks. Independent design review and before/after evidence are pending. No claim, send, approval, merge or deployment is included.
