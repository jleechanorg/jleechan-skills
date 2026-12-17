# PR #1006 exact native simulator evidence

App and fixture source: `35ceb19b297156f5a2ef0c82a1dc53df01e8a53f`. Exact contract CI: https://github.com/jleechanorg/jleechan-skills/actions/runs/50174758310/job/154731851144. All three captures are an isolated iOS 18.6 simulator with synthetic Messages fixtures and no real conversations, physical device, deployment, provider send, or account mutation. All three XCTest runs passed. Clips omit simulator startup and retain the action sequence at original speed; no screen content was changed. SHA256SUMS.txt is for these published clips.

- [scroll.mp4](scroll.mp4): before and after a new row reaches the same exact candidate, as the reader stays above the bottom with `m104`. A deliberate swipe then reaches new `m121` exactly once. This is within-candidate before/after the event, not a previous-build comparison.
- [epoch.mp4](epoch.mp4): older fixture rows before the held reply; current `m220` remains after the old-epoch response is consumed. The exact test asserts the stale page did not overwrite the store.
- [quote.mp4](quote.mp4): deliberate jump to `m115` stays visible while the obsolete load completes; the reader returns to retry, and the test verifies earlier rows applied from the same cursor. No send.

Raw recording SHA-256 (recorders held separately; not an assertion that raw bytes equal compressed clips):
- Scroll: `28cd399810aa5d2cce820aebbc403e98f220b0eb951376716c2950470a5b4133`.
- Epoch: `e32eebdbc8e897cfb81f00778bf283ff523c7474ccff050ec35846b15ce7cf4f`.
- Quote: `896b77b745a1597884fcb21c538b21e7d0f3ae78044f6f7ae147f04dd59b3b9f`.
