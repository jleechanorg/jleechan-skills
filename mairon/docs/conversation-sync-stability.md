# Protect the active composer and reading position during refresh

## Outcome

A same-lane background refresh leaves a focused composer alone and does not automatically scroll the transcript to the bottom while the user is editing.

## Non-goals

No new transcript projection, ordering, acknowledgments, cached metadata, epoch admission, correlation, outbox, delivery, reply, wire contract, or Mac desktop web renderer changes. Stable acknowledgment ordering is separate future work and must not ship with this patch.

## Acceptance

- Same-lane refresh does not replace an active draft or its composer state.
- A genuine switch still restores the newly selected lane's saved draft. A non-focused refresh still follows existing behavior.
- New tail rows do not trigger automatic bottom follow while the editor is focused. Existing explicit actions and unfocused behavior are preserved.
- Transcript row visibility, send semantics, quote/media rendering and redaction use the existing implementation unchanged.

## User stories

- While I type, a background refresh does not replace what I have typed or pull me to the bottom.
- When I intentionally switch conversations, I can still pick up the draft saved for the other lane.

## Proof plan

Exercise the same synthetic stale draft and new tail event in the old and new SwiftUI builds, record the actual screen and compare the visible text, focus and row anchor after layout settles. Re-run the native and desktop suites and compare the unchanged shipped Mac desktop bundle inputs. Do not infer live relay or device acceptance.

## Mock

The existing composer and transcript layout are unchanged. The interaction recording is the proof rather than a new layout mock.

## Risk

Incorrect scope could hydrate the wrong draft or suppress expected restoration on an explicit change. A bottom-anchor setting may interact with keyboard layout. Verify real viewport geometry in the simulator, and preserve all existing transcript and cache rules rather than adding a new projection.
