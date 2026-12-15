# Outgoing retraction: captioned simulator comparison

Before: `351ee9c57e34f0d0acac0321b7d2050e445a4cc6` plus Debug fixture and UI test only.
After: `8204565ea483f458d89fbbe7fdf253ab78cf414f` unchanged.
Both use the same disposable iPhone 17 simulator (iOS 26.5), Xcode 26.6, actual app UI, one synthetic mixed text/file send, a synthetic partial correlated relay row, and a synthetic same-GUID retraction with no relay turn identifier. No real Messages or device. Native XCTest baseline exited 65 with both expected local-bubble assertions failing; candidate exited 0. Both ran on 2026-12-15 UTC.

The captioned comparison uses short excerpts from the actual simulator screen recordings and clearly held XCTest screenshots for the immediate retraction and relaunched states. Captions are below the viewport. This is a reproducible controlled UI comparison, not a live relay acceptance run. The retraction input is bound to the test fixture and its diagnostic stage rather than inferred from a UI state. Full source recordings remain in the test evidence record. No customer data or real messages appear in the delivered media.

- Before: mixed text/file bubble remains after unsend and after relaunch, beside the unsent note.
- After: the old text, file and delivery footer are gone immediately and after relaunch. The unsent note and one-send fixture count remain.

## SHA-256 hashes

```text
dc8e64f0c06780cf45a3639a13cdf5d639bc04ab22efb36ba188e7e2c09c3081  baseline.raw.mp4
a43440118f5d47c1ace3a9fe3e60af5cb618fb19a1a4155dbb9cfed68bf2634b  fixed.raw.mp4
bb31f5c4d0e48104464fb86dfdefaa1e2dcc12738bc1ff1ffc552f8997303a0f  baseline-fixture-only.patch
1dce33632c3ccf7d114e58b8c6b7939ec70f308d50675f60abfe31b87def4971  review-clips/baseline-captioned.mp4
6ec22798456fb7be59e7c4209c56481e0a77ca9b3e79f6e39663bb016ae23c9a  review-clips/fixed-captioned.mp4
86f3b64064c0575082e3a87587b89c4379ee7af3b8548160735a0433a2db67be  review-clips/baseline-inline.gif
62891027e3d34180ce53dae90d7cb679c875d0af5492742d94c348ac20deb2cc  review-clips/fixed-inline.gif
```
