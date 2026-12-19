# PR #1053 received-file visual evidence

Exact application and fixture source: `42efb1517fabde9741822f361efe51531927f0fd`. Isolated iOS 26.5 simulator, synthetic filenames and byte counts only, no live thread, account, physical device or release. Files are the original simulator screenshot PNGs; verify SHA256SUMS.txt.

- [File tiles](file-01-names-and-actions.png): `review.md`, `notes.txt`, `proof.zip`; document icon, filename, byte count, open affordance. No viewer at rest.
- [Native preview](file-02-native-preview.png): real test tap on `notes.txt` opens Quick Look and displays the synthetic text. The exact test also dismissed it and verified the thread remains. This does not claim that Markdown and ZIP previews were separately opened.

Exact XCTest 1/1. Swift local 96 pass, 1 skip; unchanged relay 30/30. No automatic opening or extraction, and no installed-device claim.
