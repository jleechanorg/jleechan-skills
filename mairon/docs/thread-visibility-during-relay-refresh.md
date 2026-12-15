# Mairon thread visibility during relay refresh

## User outcome
After sending to Instinct, the same outgoing message stays visible as the relay catches up. A temporary cursor reset does not blank already seen incoming replies, including across relaunch.

## Scope
Change the Mairon Instinct-lane transcript and its thread cache. Do not change the send transport, migrate other lanes, disable identity checks, or replay outstanding sends.

## User stories
- When the relay matches my send ID before it has displayable content, I still see my outgoing bubble with one delivery status.
- When a cursor resets in the same conversation before the replacement page arrives, I still see the recently synced outgoing and incoming rows.
- When the healthy page returns, I see new incoming messages and exactly one outgoing copy.

## Acceptance criteria
1. Preserve the local outgoing row on a same-ID blank relay row, and suppress a redundant footer-only row while that local fallback is visible.
2. Restart cursor acquisition without erasing visible same-epoch rows when an empty reset or cursor rejection arrives, including after a normal app restart.
3. Dedupe canonical outgoing and incoming rows by their existing identities. An authoritative retraction suppresses and removes its local copy.
4. A distinct epoch clears the old relay cache instead of combining two chat histories.
5. The on-screen regression uses exactly one synthetic Send; refresh, relaunch and rehydrate do not send another turn.

## Interaction and visual proof
No new layout or user-facing control. Use the real SwiftUI composer with a Debug-only artificial relay and inspect the transcript before and after reset, relaunch and rehydration. A design mock is unnecessary because the intended view is the already-shipped bubble and transcript.

## Implementation constraints
The relay epoch is the cache identity, not the outgoing UUID. A blank matching row is not authoritative body content. Preserve a same-epoch cache only while it lacks a replacement snapshot; a populated reset or different epoch follows the existing replacement path. All fixture content is synthetic, and the fixture is disabled in Release.

## Verification
Run Swift core tests and the isolated iPhone 17 iOS simulator regression. Capture baseline failure before the production fix and verify the same input on the candidate. Real-device validation follows the separately authorized release process; this fixture does not prove which exact page the user received.
