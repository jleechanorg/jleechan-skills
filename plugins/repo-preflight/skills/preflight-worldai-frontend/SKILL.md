---
name: preflight-worldai-frontend
description: "Repo-specific Step 0 preflight checklist for worldai_frontend (mobile web and iOS): preview and DEV revision pins, simulator and dev-server checks, disposable native test accounts, capture routes, and reviewer seats. Run after the general preflight skill."
---

# worldai_frontend preflight checklist

Run the general preflight procedure first, then these repo checks. Every row below comes from a live fleet preflight on 2026-12-18; re-verify live rather than citing this page as a receipt.

## Checks

1. **Preview and DEV revision.** Check the PR preview and the DEV environment health or build-info endpoint and record the served frontend and backend revisions. DEV auto-deploys and drifted during the day, so read health and re-pin immediately before each evidence run, and re-bind any spend approval after a drift.
2. **Native runtime.** For iOS proof, confirm the simulator toolchain is installed, list available simulators, and confirm the assigned devices are booted. A Debug build installed without its dev server shows a red screen, so confirm the dev server (for example the Metro bundler status endpoint) responds before launching. Reserve the dev-server port when another lane may use it.
3. **Disposable accounts.** Native sign-in proofs used disposable DEV/staging accounts created for the run. Create them yourself. Avatar, email-confirmation, and similar proofs also need an owned fixture (a prior saved generation) or an isolated mail sink; if the runner cannot bind to the serving non-production project, report that exact gap.
4. **Capture smoke.** Web: local headless Chromium screenshot and a decoded video clip. iOS: simulator video or native test frame captures, checked by reading them back. Paid provider captures can be capped per day; check the remaining budget before planning them.
5. **Host execution.** Simulator and native builds run on the authorized macOS execution host; browser proofs run on the authorized Linux execution host. If the coding runner lacks the credential, post the exact-head script on the PR for that host's exact execution path and mark REROUTED.
6. **Reviewers.** A non-author source-review seat plus an independent visual seat, both with live receipts at the current head, satisfied the two-reviewer check. A hosted review bot that skips drafts does not fail the row when that pair is live.

## Receipt

Report the matrix rows Reviewers, Preview/DEV revision, Native runtime, Disposable accounts/fixtures, Capture, Host execution, and Git.
