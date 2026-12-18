# PR 1056 synthetic desktop browser evidence

- Candidate: `e48451b31e88932b1fa3d603a3400df1c3aefaf7`
- Base: `0c49ba76e0d0d451302d6a96f3c4393bd85f1b3a`
- Exact identical desktop tree on the recorded source and candidate: `87c0f7359e833a28f255854cdb599ad2eafef448`
- Recording was produced at `9175f949966880a8da9206fe1eb1df9fe6470f2e`, then the #1049 docs-only merge forward-synced the branch. Git tree IDs and a targeted diff verify that desktop source, fixture, and spec did not change.
- Synthetic local Chromium only. No real conversation, remote request, or send. The recording exercises the actual built desktop UI. Separately, the browser test mocks two explicit replies to check dispatch safety.
- Sequence: focus and Enter on the full-thread quote; verify three replies; Escape and verify focus; open a partial thread and verify the three loaded rows, missing-original message and disabled composer; close to the unchanged main draft.
- 41/41 unit tests, desktop build, 28/28 browser observations and 12/12 focused browser observations. Count-specific regression failed on the previous app bundle and passed here.
- Exact source diff SHA-256: `8fcc236006c2f29378744ef98ba4f9fbf8313d4d04e318c873079426c72bbd09`.
- Media SHA-256:
  - `af7c6562795b6f30de5560b378e72ce7f2844738303acc703112cf8c8dd53c49  continuous.mp4`
  - `3fe3b0ed6534f4568eb6c43918fc8016cdf905e879222688f379fd6008a3e0a5  partial-thread.png`
