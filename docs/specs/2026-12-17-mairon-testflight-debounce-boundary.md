# Debounced TestFlight reservation and ordered development installs

## Outcome
A superseded speculative TestFlight candidate with debounce enabled cannot reach reservation. The existing protected, serialized uploader remains the only submitter. The development installer policy continues to choose the oldest pending first-parent revision separately from TestFlight.

## Non-goals
No push trigger, automatic submission, device install, credentials, relay restart, schedule, live ledger migration, or change to the default manual release path. This is not an activated end-to-end deploy system.

## Acceptance
An opt-in, exact fresh tip passes the pre-reservation check. A stale tip, missing ref or malformed SHA cannot reach reserve. After reservation or an ambiguous Apple receipt, reconcile the original delivery; never replay it. Mac and paired iPhone development admission preserve chronological ledger order without asking again for already-authorized development installs. Disabled idle work does not start; existing in-flight work keeps custody.

## User story
The operator can discard a stale build before it claims the uploader, without cancelling a submission that may already have reached Apple or skipping earlier required development installs.

## Proof plan
Run the isolated selector tests, the actual reservation step with stub GitHub and Apple boundaries, and actionlint. Show the stale-candidate test fails when the guard is removed. Verify scope at exact SHA. Full host automation later needs existing operator lock/ledger integration, missed-event recovery, and approved end-to-end install and release-boundary receipts.

## Use of fixtures
A fake `gh` returns controlled tips and the test reserve command only writes a temporary marker. No real signing key, Apple request, device or live queue is used by the tests.

## Risk and recovery
A branch can move after a candidate is admitted. The serialized workflow must preserve the admitted reservation, run ID and signed identity. Keep pre-reservation coalescing separate from post-reservation reconciliation. A dropped response is not proof that no upload occurred.
