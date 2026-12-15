# Keep Mairon Chat conversational

## Outcome
Remove the tracked-task shortcut and manual per-message Check from Mac and iOS Chat.

## Non-goals
Do not change transport, automatic reply/status polling, retry safety, or direct-message threading.

## Acceptance
Chat has no Start tracked task or per-turn Check button and no waiting spinner. Sent and unconfirmed turns retain truthful passive delivery labels. Queue is the only surface with New task. The same form, validation, and stable-ID retry remain in place.

## User story
Chat reads like a conversation. When I want a tracked task explicitly, I use Queue.

## Proof plan
Test fixtures verify removed Chat controls and Queue-only submission/retry on desktop. Native iOS proof checks the same views using an isolated simulator and fixture lanes.

## Mock
Chat: sent message with a small Sent label. Queue toolbar: New task.

## Risk
Removing manual Check must not stop automatic reconciliation or introduce a resend. Keep in-flight and unconfirmed states distinct from Sent.
