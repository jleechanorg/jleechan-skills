# PR 1056: synthetic ambiguity regression media

- Candidate: `133c0e04fc0fc4400199ad9d7887ee5ddcb37346`; base `0c49ba76e0d0d451302d6a96f3c4393bd85f1b3a`; exact compared patch `b6d98fc86ca2f23a2b922af286cae0d0d96e01c7ec4cea12513f5777aea5fede`.
- Before (`e48451b31e88932b1fa3d603a3400df1c3aefaf7`): 79 decoded frames, 20 fps, 3.95 s. Opening the complete thread with conflicting restored originals allowed typing and enabled Send. No Send pressed.
- After (`133c0e04fc0fc4400199ad9d7887ee5ddcb37346`): 82 decoded frames, 20 fps, 4.10 s. Same fixture and route shows the thread and refuses the composer; pressing Escape returns to the quote; main draft untouched.
- Both stored row orders fail on old and pass on new in separate browser probes. No real messages, account, remote network requests, or send in either clip. The separate full suite used mocks for two intentional synthetic dispatches.
- Exact candidate: 42 unit tests and TypeScript/Vite build, 28 full/12 focused prior-route Chromium observations, plus 8 new ambiguity observations. `current-partial.png` is the exact new build's separate partial-thread test.

Original media SHA-256:
82e5144a742fad755cf7b8f3ae13c37193e7fe823df122d36b4e6a23b33d2f0d  before.mp4
8456c5fd1f8ffe4852605af91c00a5a8a409575a925d6abd2115db75590cc6ee  after.mp4
2475ef08808f1bd53a599becec9b1e50c90769678931a50aced3f6d1bc843041  before.png
ac2fb2ee87b18fade510aafd84bd2122fce119be222c345e5ded0137ff8a4f1d  after.png
99432e098e987918f355d723cdf5977367cd7138d152caab1dd13b33a8333ac6  current-partial.png
