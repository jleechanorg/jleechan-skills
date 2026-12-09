# Mairon native prototype

This is the first draft milestone: a SwiftUI review queue and local decision
history, using sample cards only. A recorded decision is a fixture result, not
permission to merge. There is no remote service, notification transport,
repository-policy engine, merge executor, or production configuration here.

On a Mac with a Swift 5.9+ toolchain and the macOS 14+ SDK:

    swift test --package-path mairon
    swift run --package-path mairon Mairon

Open `mairon/Mairon.xcodeproj` on a Mac and select the macOS or iOS destination
for the shared Mairon scheme. The bundle identifier is a placeholder, and no
signing team is configured in source. Keep native builds, local decision tests,
and any physical-device install receipts separate.
