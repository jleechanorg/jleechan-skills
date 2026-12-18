# /es: Exact-room adapter causal and current candidate evidence

This is the local evidence for jleechanorg/jleechan-skills#1045 at head `3dcc3137925a57ddb44cde78e69020c1ac33ddf4` over `0c49ba76e0d0d451302d6a96f3c4393bd85f1b3a`. The same-PR committed specification at `docs/specs/2026-12-17-mairon-exact-room-transport.md` defines the tested acceptance and exclusions. The source and test bytes are unchanged from `cacb37ac` to the specification-only head, but this evidence contains a fresh run on the new exact source/test bytes. Results are authored evidence, not an independent `/er` verdict.

## Claims and original outputs from this replay

- [Process-lock RED](process-lock-prior.txt): exact earlier e271110b implementation with current test fixture opens another authenticated local SQLite connection and unexpectedly releases the held lock. [Current GREEN](current-all.txt) includes the independent subprocess's blocked/acquired checkpoints and private-file clauses.
- [Binding RED](binding-prior.txt): exact earlier fe58a6bd implementation fails both matching/different text cases after the synthetic worker switches binding during historical lookup. [Current GREEN](current-all.txt) includes re-probe outside the write transaction, blank uncertain history response, no cached foreign reply poll and no second send.
- [Reply and lock mapping RED](reply-contention-prior.txt): exact bd140952 before the CodeRabbit dispositions. A longer verified reply cannot settle and a busy SQLite BEGIN raises raw OperationalError. [Current GREEN](current-all.txt) includes pre-send no dispatch/typed error, read/write status uncertainty, later verified reply without reopening dispatch, and the 16,001-character verified reply.
- [Current GREEN](current-all.txt): twenty-four tests and eight subtests across registration persistence, no alias or stale rebind, private SQLite, separate local Muse and Gemini socket interfaces, direct-parent validation, no duplicate sends and room evidence. No renamed or deleted tests in the specification-only commit.

[Run manifest](manifest.json) records separately each exact implementation revision, test fixture revision, Git blobs, raw and share-safe digests, display sanitization, selected command and exit status. [Hashes](SHA256SUMS) cover the published original replay outputs after path-only sanitization. The private original prior captured runs are not mislabeled as these fresh reproductions. The test filenames/fixtures in the candidate are the runnable proof. All socket replies are synthetic; filesystem, SQLite and independent local process behavior are real.

## What this does not prove

No actual provider browser worker, `/v1/chat` production route mount, live room event, third-party message send, owner account reset or no-replay under a real owner reset. Those are outside this adapter proof and must be separately verified before any actual rollout. No user-facing visual behavior exists in this patch. Hosted CI is separately verified against this candidate through the PR's own check rollup; this bundle does not substitute a local pass for one.
