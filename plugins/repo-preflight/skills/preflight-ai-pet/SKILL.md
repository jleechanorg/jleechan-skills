---
name: preflight-ai-pet
description: "Repo-specific Step 0 preflight checklist for ai_pet: loopback preview, local database emulator and SDK, browser capture fallback, evidence branches, and reviewer seats. Run after the general preflight skill."
---

# ai_pet preflight checklist

Run the general preflight procedure first, then these repo checks. Every row below comes from a live fleet preflight on 2026-12-18; re-verify live rather than citing this page as a receipt.

## Checks

1. **Runtime.** Serve the loopback preview and load it in a real browser. Run persistence, lease, and recovery checks against the real local database emulator with the pinned SDK and synthetic data. Record exit codes and require the fixture to observe real progress, not just startup.
2. **Test data.** Emulator runs with synthetic data cover these lanes; a live DEV account was not needed. If a lane needs one, create a disposable non-production account yourself and mark it as a test user.
3. **Capture smoke.** Take a browser screenshot and a short recording, then decode the frames. When the system browser launcher has no executable and the automation browser download is refused, an official browser-for-testing build plus the installed media encoder passed the recorder smoke. Captioned terminal recordings of emulator runs are acceptable CLI-style receipts when decoded and checked.
4. **Host execution.** Browser proofs that would normally run on the authorized Linux execution host can run locally through the fallback above. Otherwise post the exact-head script on the PR for that host and mark REROUTED.
5. **Git.** Private code branches and exact evidence branches written and read back prove the delivery path.
6. **Reviewers.** Two non-author internal reviewer seats on different models delivered live source reviews at the exact head. A hosted review bot returned a rate-limit notice, and browser review services were signed out or redirected; treat those as channel limits and use the independent seats. A source review is not a closing stamp.

## Receipt

Report the matrix rows Reviewers, Runtime/emulator, Test data, Capture, Host execution, and Git.
