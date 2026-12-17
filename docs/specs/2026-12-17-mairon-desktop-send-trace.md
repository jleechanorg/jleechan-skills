# Trace local desktop sends before moving them to the relay outbox

## Problem
A lagging send looks like the app or Messages is stuck. The desktop records the draft and turn locally, but the app proxy and relay do not record request entry. The relay's first timestamp comes just before the Messages handoff. That makes the gap before that timestamp hard to diagnose.

## Scope and user flow
When an Instinct plain-text send is saved, capture its turn ID and enqueue time. The installed proxy records its forward time and the existing relay records receipt, local durable acceptance, Messages dispatch and acceptance, and a verified reply. Show the milestones for one turn on the local Mac. Neither the app nor a logging failure may create, resend or reinterpret a message.

## Output and examples
A line has only UTC time, milestone and canonical turn ID, for example `{"at":"2026-01-01T12:00:00.000000000Z","turn_id":"10000000-0000-4000-8000-000000000001","phase":"relay_entry"}`. A missing hop is unknown, not permission to resend. Do not store message text, attachment data, credentials, destination details, thread content or connection payloads in diagnostics.

## Boundaries
No new listener, external logging, account grant, provider, or notification. Limit retention to two bounded local files plus the OS-native enqueue diagnostic. Native input only from the installed main-frame loopback origin, with a canonical UUID. Relay diagnostics use the existing authenticated loopback path. The outbox must not be enabled until it has its own migration and duplicate-send evidence.

## Failure and migration behavior
Failed logging is nonblocking; retain the existing user-visible message state. Old uncertain or already-handed-off turns do not return to the send queue. Existing relay receipts win over local display state, with destination revision preserved. Do not silently resend an old incident as a test.

## Acceptance tests
Test synthetic IDs across app enqueue, proxy forward, authenticated relay entry and a fake Messages handoff/reply. Verify phase ordering and stable ID, missing phase visibility, and absence of text or tokens. Cover malformed origin/ID, private-path permissions, nonblocking failure and rotation. For the separate outbox step use process restart, repeated enqueue, handoff rewind control, incompatible destination revision, and ambiguous history migration tests. No real conversations or device install are required for these gates.

## Deployment and verification
Keep the patch in a dedicated branch until current desktop renderer custody clears and the normal review workflow accepts exact-head Mac evidence. No live use, restart, or app distribution during this work.
