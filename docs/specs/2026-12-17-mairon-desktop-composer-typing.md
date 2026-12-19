# Stop desktop typing from rerendering long conversations

## Outcome
While the operator types in the desktop composer, only the draft controls render in response to ordinary keystrokes. Transcript rendering stays independent of draft text.

## Non-goals
No new styling, viewport policy, send protocol, provider behavior, schema, queue, native keyboard API or change to the old experiment branch. No deploy or real conversation is needed for this performance slice.

## Acceptance
A matched local desktop fixture with hundreds of visible turns keeps text, input focus, element identity, selection and persisted draft accurate during typing and mid-string edits without reformatting transcript rows. Same-lane durable handoff consumes only its own draft, and failed persistence never sends the unsaved draft. No caused network send in the typing-only check.

## User story
When the operator writes or edits a long message after a long desktop chat, the composer keeps up without the transcript making each keystroke slow. A draft remains recoverable after storage errors or a restart.

## Proof plan
Compare empty and long synthetic history with packaged baseline assets and candidate assets on the same Mac WKWebView. Verify real browser caret/focus behavior, deterministic transcript reformat count with a failing baseline, unchanged representative screenshot layout, existing draft-recovery test, full desktop unit tests and build. Scope timings to the synchronous render path, not real-device paint.

## Use of fixtures
Serve assets and fake account/relay responses only over isolated loopback. No live messages, paid providers, installed-app changes or private chat text.

## Risk and recovery
Drafts can diverge if the send path reads a separate state. Use one current draft store and keep the existing persist-marker, durable turn, dispatch order. Preserve the save warning and no-send failure behavior. To revert, restore the prior composer subscription without changing storage format.
