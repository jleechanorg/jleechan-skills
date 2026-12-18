# Open a desktop reply thread from its quote

## Outcome
Open a focused thread from a quote in desktop Instinct chat. Display the loaded original and its replies; let the reader go back to the same quote and reading position.

## User story
When a reply comes in during a busy chat, I can read the conversation it belongs to without losing my place or disturbing the draft I was editing in the main chat.

## Non-goals
No mobile layout change, offscreen history fetch, native Messages threading, provider expansion, or new send transport. The thread view is a projection of rows this lane has already loaded.

## Acceptance
- Enter on an actionable quote opens the thread and moves keyboard focus inside. Show loaded replies in order, excluding unrelated turns. Explain partial history where the root is missing.
- Back and Escape restore focus to the exact quote without moving the underlying chat. Draft text and the quote in the main composer are untouched.
- A send requires an explicit action and a still-current, verified reply target on the same lane. A missing, ambiguous, or old-revision target disables the thread send. A confirmed refusal preserves the thread draft. Offline thread text stays in the unsent editor, not in the chat’s general send queue.

- If the durable send reservation fails, the open thread is the only retry path. It retains the in-memory draft while the page stays open; a full reload must not resurrect an ordinary sendable row. No request is made before durable reservation.

- An accepted destination refresh invalidates the send guard before the UI update. If an already-open draft loses its root or destination revision, its original text remains visible and copyable in that view, but cannot be sent to a newly loaded target.

## Proof plan
Build the exact desktop candidate, run desktop unit tests, and exercise the wired app in Chrome with a synthetic relay. Verify entry, close/focus, ordering, disabled controls, separate drafts, refused/accepted replies, and the count of outgoing attempts. Inspect the baseline and candidate at the same viewport. All test replies must be intercepted; nothing goes to a live sender.

## Mock
A chat quote in the underlying desktop transcript opens a panel with Back, the original, ordered loaded replies, and a thread-only composer underneath. Where no verified target is available, show a plain explanation instead of an active send button. The paired Chrome fixture in this PR defines both states.

## Risk and rollback
A stale target can send to the wrong conversation and accidental layout changes can lose the reading position. Bind sends to the lane/revision/target immediately before dispatch and require a press. Revert the quote entry and thread panel to restore the prior in-chat jump behavior; no data migration is required.
