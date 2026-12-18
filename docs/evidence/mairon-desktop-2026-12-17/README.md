# Mairon desktop verification, 2026-12-17

Synthetic loopback captures only. No private conversation, actual message send, provider account, credential, native-device capture, or production endpoint was used.

| PR | Source under test | What the frames show |
|---|---|---|
| #1056 | Baseline c7cb814803f85d83a00d023e349a153101e8349b, desktop source unchanged from fa763ff2993d8c27d03b720d7bd48cf69fc0d288; candidate d95299acfd2f86ba8cf7141acc9cd739a0015604 | `mairon-thread-visual-before.png` and `mairon-thread-visual-after.png`: same quote activation. Candidate displays the original and ordered replies in a focused panel. Chromium 25/25; baseline did not open the panel. |
| #1063 | Baseline d95299acfd2f86ba8cf7141acc9cd739a0015604; candidate 03cd1a4fa11dac9c3ebdbd0d53136534988b7761 | `mairon-scroll-visual-before.png` and `mairon-scroll-visual-after.png`: both frames after the same held row arrives. Baseline jumps; candidate stays at the prior reading row. Baseline one expected failure; candidate Chromium 28/28. |
| #1050 | Baseline c7cb814803f85d83a00d023e349a153101e8349b; candidate d01029f845d34af71b237d961f98393e9837bf67 | `mairon-typing-visual-before.png` and `mairon-typing-visual-after.png`: same 300 synthetic turns, focused draft and middle edit. Layout unchanged. Instrumentation recorded 7,800 timestamp reformats versus zero in that run. |
| #1061 | fa2a24f0b7813b331164f10582bad85a88453dd9 (runtime paths unchanged at ed32ecdb8a8f99b5ecc8ea151dc55ea84b61aee5) | `mairon-assistant-directory-wide.png` and `mairon-assistant-directory-narrow.png`: synthetic isolated component, no navigation or live wiring in this PR. |
| #1064 | 6e9989b288b3e4e6d4ddf7aeff880f855eef1252 | `paired-assistants.png`: real loopback desktop and paired relay with eight synthetic configured identities. |
| #1065 | 67d2f946f874def7cea7765fb8d3257c50efc06f | `paired-assistant-workload.png`: eight synthetic seats and handoff counts. Seven remain unknown. Separate browser assertions checked Unknown and verified zero after exact re-registration. |

These outcomes are not independent voter receipts or release approval.
