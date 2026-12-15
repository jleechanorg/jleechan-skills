# Independent review receipts for Mairon PR 988

Exact candidate `8204565ea483f458d89fbbe7fdf253ab78cf414f`; base `70a22c884ae3d2e745aef3a1c4a7cb2938495078`.

These are attributed summaries of the original review receipts. The receipt timestamps and SHA-256 bindings refer to the complete original reviewer texts, retained in the private review history and independently recoverable by the final reviewer. They are not GitHub review votes or author reruns.

| Reviewer | Original receipt time and SHA-256 | Verdict and coverage at the exact candidate |
|---|---|---|
| Coder, independent source | 2026-12-15 07:58:50 UTC, `841608d53eb7f1c1e327471ac21b87be6a15cade20f8977054983bd8bd21ba85` | APPROVED. Rechecked all six changed paths at exact head against the previous full review, confirmed both original P1s stay closed and the correlation-loss P1 is closed. Confirmed cache scope cannot take identity from an inbound, different GUID, different epoch or placeholder, and no old body, file or delivery status comes back. |
| Duet, second independent source | 2026-12-15 07:59:32 UTC, `bf74748ab789fec0602120745ca7f4ae0e0075c4e5eceb418524059819256261` | APPROVED. Rechecked the correlation delta and read the exact-head store; carried forward full-base review coverage of the unchanged visibility, same-epoch refresh and epoch-wipe paths. Confirmed negative controls and Debug-only fixture. |
| Duet, visual evidence | 2026-12-15 08:13:00 UTC, `8911e0345cb034760ef2c7dc8ab25a388f472496bad802697004f8f53324b72a` | VISUAL APPROVED at `8204565e…`, retraction/relaunch claim. Independently decoded both MP4s at evidence ref `c996a160…`, verified SHA-256 prefixes `1dce3363` / `6ec22798`, inspected 1fps contact sheets and full-resolution frames, and matched the captions. Before retains local body/file/Sent footer next to Message unsent after retraction and relaunch; after only Message unsent, with one synthetic send. Not a separate source vote, not approval of unreviewed screenshots, and not live-relay acceptance. |

Source path set: `mairon/Sources/Mairon/LaneThreads.swift`, `mairon/Sources/MaironCore/ThreadStore.swift`, `mairon/Mairon.xcodeproj/project.pbxproj`, `mairon/Tests/MaironCoreTests/ThreadStoreTests.swift`, `mairon/UITests/ConversationUITests.swift`, `mairon/docs/thread-visibility-during-relay-refresh.md`.
