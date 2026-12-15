# Mairon #990 simulator evidence

PR head `7d594d29a14c3e8592c96465d1251a34934477b4`, base `94ad3a99085c02b9d730dc28a37eecc712ca5a98`. iPhone 15 Simulator, iOS 26.5, Xcode 26.6. No physical iPhone, accounts, live messages or relay calls.

`red3-*`: original behavior plus only the synthetic test seam. `green-*`: same indefinite-failure fixture after the fix, earlier PR head `65181816c82ecfc71a400dbc84a54bed776d532d`. The latest synchronized fixture row vanishes in RED without a stale warning and remains with the warning in GREEN.

`recovery-*`: exact-head one-shot failure test. The last synced row remains while the warning is shown. Successful polling on the original cursor delivers one new row and clears the warning. Tapping Load earlier messages shows the earlier row without duplicating the recovered row. The continuous recording is an actual simulator display capture from before the test opens the app. `recovery-review.mp4` is a size-reduced copy of the same continuous sequence, not a reenactment. The XCUITest checks the warning, retention, recovery and earlier paging. It does not establish the trigger on a physical device or prove live cross-device delivery.

SHA-256 hashes are in `SHA256SUMS`.
