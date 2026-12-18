# Mairon exact-room transport contract

## Outcome

Make a backend-only adapter that can describe and, when separately authorized and provisioned, use one exact room binding: provider, account, room and generation. Keep the authorized room isolated across registration, restart, send, status and duplicate requests. This PR delivers the local adapter, registry and socket client. It does not activate any provider worker.

## Non-goals

Do not register a live Muse or Gemini worker, operate an actual room, mount or deploy the adapter on an existing relay, read or export browser credentials, add attachment or threaded-reply transport, or reset a real account. No scheduled scanning, additional decision maker, new permission, provider fallback, or automatic retry is authorized by this specification. The room routing limits in `mairon/SOUL.md:161-169` remain in force.

## Acceptance

1. Private registration admits an exact, reachable worker only. Same binding can be registered twice without a duplicate. Wrong, unproved, changed or aliased binding cannot become writable, including after reopening stored state. The built-in Instinct lane is not provisioned by this adapter. Only initial authorized registration provisions a ledger. Reopening or repeating an existing registration must use the paired owner-private, versioned content checkpoint and existing history, never recreate a missing file or repair an empty schema. Loss of a live registry or ledger, or replacing either with an older otherwise valid database, leaves the lane unavailable rather than allowing a second registration or repost. The checkpoints cover exact lane registrations and each reservation, send receipt and reply receipt, including changes that leave the row count unchanged. A checkpoint written without the corresponding SQLite commit also blocks the lane until separately reconciled. Missing or unsafe local state stays unavailable.
2. Reserve each work ID durably before dispatch. Concurrent or restarted duplicates never repost. Wrong binding, missing authoritative send receipt, or unverified direct-parent reply cannot disclose an earlier payload, message ID, reply ID or cached text. For an existing receipted ID, finish the SQLite transaction and verify the room again before comparing caller text or returning history. Equal and different caller text both get a blank uncertain result when that binding is no longer proved.
3. A pre-dispatch ledger failure makes no remote call to send; recovery uses the typed room error. Post-attempt storage failure or unresolved status contention exposes no text and does not retry the send. A status read that sees a well-formed same-instance witness with a different digest releases the old snapshot and makes one stable recheck under the SQLite writer lock. If that lock is unavailable or continuity still differs, withhold all receipt data. Missing, invalid or foreign witnesses are never retried. Owner-private SQLite access must preserve an independent writer's inability to acquire the held write lock when another adapter connection opens the same file.
4. Verified same-room replies require a direct-parent receipt and valid IDs. Inbound reply text must not be rejected solely by the outbound prompt length rule. The production runner's full response envelope remains bounded. Unsupported attachment and threaded-reply capabilities stay false.
5. The local no-replay cases count as acceptance for the adapter boundary only. Real provider-worker identity, owner reset and no replay across an actual worker/account reset are **not verified** and remain explicit prerequisites for a separate live rollout. A static reviewer's non-attestation is not a waiver or a failed synthetic case.

## User stories

No user-facing change in this PR. As the separately authorized relay operator, I can inspect whether an exact preprovisioned room is available and rely on blank uncertainty when the binding or receipt cannot be proved. I cannot treat a successful registration or a passing test as permission to send.

## Proof plan

Run `PYTHONPATH=scripts python -m pytest -q tests/test_mairon_room.py tests/test_mairon_room_registration.py`. Use the checked-in offline fixture workers over real local Unix sockets, private temporary SQLite files, an independent process-lock probe, and synthetic identities only. Trace each acceptance item to observable cases: registration replay/reopen and alias/rebind rejection; concurrent duplicate and cached-receipt binding refresh with identical and different text; independent SQLite write contention before, after and during status; direct-parent correlation and long verified response. Retain the causal prior-code failures, current exact-head passes, and separately verified required hosted rollup. Obtain two independent full-source receipts, required specialist and closing evidence adjudication, then independent canonical closeout. The separate actual provider-worker rollout needs actual authorized worker observations; a mock cannot establish them.

## Mock or exemption

No visual mock or media: the patch changes only backend transport and tests, not layout or rendered interaction. Fixtures deliberately simulate worker observations; real integration proof here comprises socket, filesystem, SQLite and process boundaries, not upstream browser sessions.

## Risk

A stale or incorrect binding could send to or disclose another room. A ledger failure could permit duplicate work or expose a previously stored reply. Fail closed at the exact binding and receipt boundary; keep no external/browser secrets or active worker assumptions in test evidence. Owner-only local path and socket checks constrain the trust boundary; they do not protect against an already compromised owner process, coordinated tampering of both a database and its witness, or loss of every copy. Known limitations include constructor/storage exceptions and malformed or oversized wire envelopes, which are not evidence of delivery. Count-only checkpoints from an earlier draft are not upgraded automatically; a checkpoint-format mismatch is unavailable. A live deployment, placement change, or real account reset requires a separate authorized review and verified rollout plan.
