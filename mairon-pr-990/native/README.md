# Mairon #990 native simulator evidence

These are selected lines from the retained tool output, not retyped summaries. Scratch paths and simulator IDs were replaced with `$Q` and `$SIM`. Unrelated lines and full machine logs are omitted. `SHA256SUMS` binds these scrubbed files. Each log excerpt names the original log and records its SHA-256. `SOURCE-IDENTITY.txt` binds reconstruction of the RED test seam and first GREEN against the exact committed source files. The exact successor only adds compile-gated fixture and test code. No physical device or live relay was used.

- [RED](RED.txt): base `94ad3a99085c02b9d730dc28a37eecc712ca5a98` with the test-only seam and harness, exit 65 on the expected retention assertion, not on a compilation failure.
- [First GREEN](FIRST-GREEN.txt): same seam and fixture, five production substitutions, 2/2. Both source files match first GREEN `65181816c82ecfc71a400dbc84a54bed776d532d` byte-for-byte.
- [Successor iOS](SUCCESSOR-IOS.txt) 2/2 and [Swift](SUCCESSOR-SWIFT.txt) 72/72: `7d594d29a14c3e8592c96465d1251a34934477b4`. Before recording, both staged source files were checked against the clean, hosted successor head.
- Capture: [run](CAPTURE-TEST.txt) exit 0 and 1/1, [recorder](CAPTURE-RECORDER.txt) started/completed. [Published media and hashes](../SHA256SUMS). Run and recording refer to the same iPhone 15 Simulator on iOS 26.5, isolated synthetic history. The original continuous file was read back byte-for-byte. The one-shot fixture source and test, not the pixels, prove the forward retry cursor and deduplication.

## Reproduce the same tests on a disposable simulator

Use Xcode 26.6 with the iOS 26.5 simulator runtime. `REPO` is a clean source clone with the exact commits, `PROOF` is the absolute path to this evidence folder. Do not point these commands at a physical device. Archive paths and simulator identity can differ from the original run. The exact original invocations, with those values scrubbed, are in the individual receipts.

```bash
export DEVELOPER_DIR=/Applications/Xcode-26.6.app/Contents/Developer
Q=$(mktemp -d); mkdir "$Q/source"
BASE=94ad3a99085c02b9d730dc28a37eecc712ca5a98
HEAD=7d594d29a14c3e8592c96465d1251a34934477b4
P="$Q/source/mairon"
git -C "$REPO" archive "$BASE" mairon | tar -xf - -C "$Q/source"
python3 "$PROOF/red-seam.py" "$P"
python3 "$PROOF/red-harness.py" "$P"
SIM=$(xcrun simctl create 'Mairon #990 evidence' com.apple.CoreSimulator.SimDeviceType.iPhone-15 com.apple.CoreSimulator.SimRuntime.iOS-26-5)
xcrun simctl boot "$SIM"; xcrun simctl bootstatus "$SIM" -b
same='-only-testing:MaironUITests/ConversationUITests/testRelayDowngradeKeepsLatestSyncedConversation'
pages='-only-testing:MaironUITests/ConversationUITests/testInstinctThreadShowsMessagesSentOutsideMaironAndPagesEarlier'
recovers='-only-testing:MaironUITests/ConversationUITests/testThreadRecoversAfterOneUnsupportedPollAndCanPageEarlier'
ios() {
  local run="$1"; shift
  xcodebuild test -project "$P/Mairon.xcodeproj" -scheme Mairon -destination "id=$SIM" -derivedDataPath "$Q/dd" -resultBundlePath "$Q/$run.xcresult" -parallel-testing-enabled NO CODE_SIGNING_ALLOWED=NO ONLY_ACTIVE_ARCH=YES "$@"
}
red_status=0; ios RED3 "$same" > "$Q/RED3.log" 2>&1 || red_status=$?
test "$red_status" = 65
grep 'XCTAssertEqual failed.*An unsupported history response must not drop' "$Q/RED3.log"
python3 "$PROOF/first-green.py" "$P/Sources/Mairon/LaneThreads.swift"
ios GREEN "$same" "$pages"
git -C "$REPO" archive "$HEAD" mairon | tar -xf - -C "$Q/source"
ios RECOVERY "$recovers" "$same"
(cd "$Q/source" && swift test --package-path mairon --scratch-path ../spm)
xcrun simctl status_bar "$SIM" override --time 9:41
xcrun simctl io "$SIM" recordVideo --codec=h264 --force "$Q/recovery-continuous.mp4" > "$Q/video-record.log" 2>&1 &
REC=$!
ios VIDEO "$recovers"
kill -INT "$REC"; wait "$REC"
xcrun simctl shutdown "$SIM"
```
