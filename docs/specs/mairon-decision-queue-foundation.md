# Mairon decision queue foundation

## Outcome

Keep explicit decisions in the supervisor's existing queue transaction so that authenticated owner surfaces can eventually work from one record. This draft provides the local foundation and synthetic client previews.

## Non-goals

No deployed intake or owner endpoint, message send, notification, automatic approval, change to the existing PR decision workflow, release, or access change.

## Acceptance

- A local adapter may identify a configured source by alias. The supervisor maps its route and correlation, rejects an unrecognized or disabled source, and refuses an event ID reused with different content.
- An `ask` or `human_decision` entry names its owner-only `gate`: one of `merge`, `force_push`, `delete`, `credential`, `spend`, `prod_deploy`, `store_distribution`, `external_message` or `owner_choice`. The supervisor rejects a missing or unknown gate, and rejects a `blocker` that carries one.
- Two choices requested for the same upstream request may produce two decision records. A repeated delivery does not add a second record.
- An owner-side answer records a receipt once for the exact open decision, revision and basis. A decision receipt does not execute external work. The shared work bearer cannot operate the decision queue.
- On explicit development fixtures, the existing Cards view shows a decision, its options and what happens if unanswered. Production builds do not load the fixture.

## User stories

- As the owner, I can distinguish a decision that requires me from routine assistant status.
- As a verified source, I can recover the receipt for my own event without listing other sources' cards.

## Proof plan

Run supervisor unit and process-level tests, including restart and simultaneous answers. Run parser tests without a real messaging route. Build desktop in production mode and inspect a local synthetic Cards preview. Native simulator proof and real account routing are pending and must not be inferred from fixtures.

## Mock

Cards → Needs decision → Confirm fallback checkout → Wait (recommended) or Use the spare checkout. If unanswered, wait without changing files. This is synthetic and is not a live action control.

## Risk

Source aliases are provisioning references for trusted local adapters, not remote authentication. UI previews are not wired to the protected owner route. Keep both disabled by default until the actual transports and authorization are separately verified.
