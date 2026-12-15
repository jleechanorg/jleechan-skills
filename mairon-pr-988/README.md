# Mairon PR 988: outgoing retraction simulator evidence

Source head: 8204565ea483f458d89fbbe7fdf253ab78cf414f. Base: 70a22c884ae3d2e745aef3a1c4a7cb2938495078.

On a disposable iPhone 17 simulator, one synthetic mixed text/file send was followed by a correlated text-only relay row, then an explicit same-GUID retraction without a turn UUID. No real Messages or physical device action occurred.

RED at 351ee9c57e34f0d0acac0321b7d2050e445a4cc6 plus test-only changes: local text bubble count was 1 instead of 0 after the retraction and after relaunch. Swift RED reproduced the identity loss in normal and same-epoch reset paths, and a separate RED assertion rejected reusing the previous delivery status. Final GREEN: three selected native XCTest cases and 71 Swift core tests passed. Both supplied final frames visibly show only the unsent note, with no prior content or delivery footer. They are static state receipts, not a video or a live Messages relay acceptance result.
4a67db984e6f898517db6297785b88cc84a0b9cd49ffca86ca5d67a889bc6271  after-relaunch.png
8f1894ad8a073c9f7acc97a74fe25b319e78679e930c0dfd0a37a6b0ab8c8413  after-retraction.png
