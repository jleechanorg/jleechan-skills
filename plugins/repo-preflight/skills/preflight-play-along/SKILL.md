---
name: preflight-play-along
description: "Repo-specific Step 0 preflight checklist for PlayAlong: local demo runtime, mobile emulation, local database rules, offline capture, and operator-held deploy. Run after the general preflight skill."
---

# PlayAlong preflight checklist

Run the general preflight procedure first, then these repo checks. Every row below comes from a live fleet preflight on 2026-12-18; re-verify live rather than citing this page as a receipt.

## Checks

1. **Local runtime.** Serve the local demo and run the no-sign-in demo flow in a real browser: onboarding questions, the suggested activity, automatic advancement after independent successes or assisted attempts, and persistence across reload. Run mobile emulation for the phone layout, and include keyboard paths such as reset confirmation and focus recovery.
2. **Test data.** Check local database emulator rules and synthetic persistence. Keep the local copy free of sign-in, model calls, and cloud writes.
3. **Capture.** Desktop screenshots and a decoded video of the local run.
4. **Deployed verification.** Live cloud deployment, Google sign-in, per-account save/restore across devices, and deletion are verified only after deployment. When the operator reserved the deployment, mark the row HELD-BY-OPERATOR and continue offline work. A cloud CLI with no authenticated identity is a sign-in gap, not an API outage.
5. **Git.** Owner-private source attachments and the private review site proved delivery for offline work. If the target repository is not visible to the authenticated connector, keep publication off until deployment and testing pass; that does not block offline lanes.
6. **Reviewers.** Use two independent non-author reviewer seats; the private review site can carry review material.

## Receipt

Report the matrix rows Reviewers, Local runtime, Test data, Capture, Deployed verification, and Git.
