# Assistant Directory projection and reusable view

## Outcome
Represent configured assistants and verified room or workload observations without treating a transport status as an assignment. Render the result in a keyboard-operable component.

## User story
I can tell apart assistants that share a display name, see whether each is registered, and distinguish a known idle status from an unknown or stale one.

## Non-goals
This slice does not add the app navigation, a live status producer, account registration, work assignment or cancellation, provider polling, or room navigation. A paired caller still has to verify the exact selected room before opening it.

## Acceptance
Keep one row per stable registry identity in input order. Unregistered identities cannot expose work, timestamps, or room controls. Only fresh, exact account/revision observations can supply work and room data. Discard contradictions that have the same timestamp. Expired work is visibly stale without exposing its old title; missing evidence is unknown, never idle. Only a fresh exact HTTPS room on a caller-allowlisted origin exposes an action. Keyboard use and status text work without color alone.

## Proof plan
Run the desktop unit suite and production build. Use a synthetic fixture with eight distinct identities, duplicate names, one exact room, and expired, mismatched and unregistered routes. Check wide/narrow layouts, keyboard activation and no real requests. Test missing, reordered and conflicting receipts in the projection directly.

## Mock
A directory header over eight cards; each card names an assistant and shows Registration, Current task and Last verified. One eligible row shows Open room; stale or unregistered rows do not. Narrow layout stacks the same fields without hiding entries. The separate paired integration is responsible for replacing synthetic input.

## Risk and rollback
A joined receipt must never attach to a different account or revision or imply an unverified room. The pure projection rejects mismatched bindings and does not persist or send. Without this module, existing navigation is unchanged; revert this component and projection before enabling paired consumers.
