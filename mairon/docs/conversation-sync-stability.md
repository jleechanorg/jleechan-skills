# Keep the conversation steady during sync

## Outcome

A focused composer keeps its live draft while its conversation refreshes. The iMessage transcript uses one stable order for relay rows and local optimistic rows.

## Non-goals

No change to reply transport, lane registration, delivery receipts, or desktop web layout. No release or device installation is part of this change.

## Acceptance

- Hydrate a stored draft on a genuine lane/origin switch, never as part of a same-scope refresh while the composer is focused.
- Sort visible rows by message timestamp, then stable row ID. For a known local send (or a locally cached answer with a recorded receipt), keep the local placement when exactly correlated relay evidence replaces it. Unknown or ambiguous claims never acquire the local identity.
- Preserve existing tombstone, media and quote behavior. Keep the scroll-to-quote action. Do not auto-scroll to the bottom while the composer is focused.

## User stories

- While I type, a reconnect or lane refresh does not replace what I have typed or pull me away from the messages I am reading.
- When my message arrives late in the relay history, it stays in the same place relative to surrounding messages instead of jumping to the end.

## Proof plan

Run discriminating synthetic tests against the old draft hydration and separate row ordering, then the focused and full Swift suites, the desktop web tests and build, and an unsigned generic iOS simulator build. Directly verify focused typing and pinned scroll behavior in a synthetic simulator interaction before claiming visual acceptance. No physical-device or live relay evidence is implied.

## Mock

No visual redesign: preserve the existing message row, composer, spacing, header, and keyboard controls. The changed behavior is tested in the existing layout rather than illustrated by a new mock.

## Risk

A correlation mistake could associate or move a row belonging to another turn, and anchor changes could disrupt quote navigation. Keep IDs scoped and use exact validated turn keys only for unambiguous claims. Scope cache placements to retained conversation history and clear them on an epoch change. Preserve established filtering and redaction rules.
