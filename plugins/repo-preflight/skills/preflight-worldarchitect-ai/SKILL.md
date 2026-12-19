---
name: preflight-worldarchitect-ai
description: "Repo-specific Step 0 preflight checklist for the worldarchitect.ai backend: preview health and revision pins, disposable non-prod fixtures, capture smoke, host-side proof scripts, and reviewer seats. Run after the general preflight skill."
---

# worldarchitect.ai preflight checklist

Run the general preflight procedure first, then these repo checks. Every row below comes from a live fleet preflight on 2026-12-18; re-verify live rather than citing this page as a receipt.

## Checks

1. **Preview server and revision.** Request the PR preview's health or build-info endpoint and confirm HTTP 200 with the expected backend head and bundled frontend revision. One preview timed out once and passed on a single retry, so retry once before recording FAIL. Record both revisions; a preview built on an older base does not prove current-base behavior.
2. **Disposable guest or test identity.** Guest-save and recovery proofs need a disposable guest lease or a marked non-production test identity. Create disposable DEV/staging accounts yourself and mark non-production test users where supported. In the 2026-12-18 audit the coding runner had no project-bound admin or emulator binding to the serving non-production project, so a marked account alone did not create the guest lease or saved opening. If that binding is missing, use the documented provisioner or an emulator-backed fixture, and report the exact missing binding instead of creating an unmarked account or sending real mail.
3. **Capture smoke.** A local headless Chromium screenshot plus a short video, encoded and decoded, is the smoke test. When the bundled recorder is missing, record through Chromium's own stream and encode with the system media encoder, then decode the clip.
4. **Host-side proof.** When the coding runner lacks the remote execution credential, post the exact-head proof script on the PR for the authorized Linux execution host (browser automation with Chromium), targeting its exact execution path with single-quoted heredocs. Mark the row REROUTED and keep coding.
5. **Git.** A no-op write through the authenticated repository connector, read back at the same SHA, proves the evidence-branch path without moving a PR head.
6. **Reviewers.** Two internal reviewer seats on different models, neither an author, each reading the exact head through authenticated repository access, satisfied the two-reviewer check. Two probes that share one channel do not.

## Receipt

Report the matrix rows Reviewers, Preview/revision, Disposable identity/fixture, Capture, Host execution, and Git, each with PASS, REROUTED, N/A, or FAIL and the exact error.
