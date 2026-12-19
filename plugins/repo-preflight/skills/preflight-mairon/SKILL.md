---
name: preflight-mairon
description: "Repo-specific Step 0 preflight checklist for mairon: signed native fixtures, dedicated simulators, desktop build and tests, remote execution host checks, and reviewer seats. Run after the general preflight skill."
---

# mairon preflight checklist

Run the general preflight procedure first, then these repo checks. Every row below comes from a live fleet preflight on 2026-12-18; re-verify live rather than citing this page as a receipt.

## Checks

1. **Runtime.** iPhone lanes: build and run the signed synthetic-network fixture on a dedicated simulator and capture the state sequence the claim needs. Desktop lanes: build the desktop web assets and run the Node test suite. Rust relay lanes: run the Rust test suite and track wire-parity status separately.
2. **Host execution.** Native builds, simulators, and installed-app inspection run on the authorized macOS execution host through its exact execution path. Verify the returned hostname. A busy or 503 response is contention: retry immediately. Inspecting an installed app through a local loopback endpoint needs a task-owned browser profile, never a personal one, and a gateway health response alone is not UI access.
3. **Capture.** Native test frames and simulator captures, read back. For installed-app bugs, confirm the captured asset matches the installed build byte-for-byte, and confirm the installed bundle is the app the bug affects (desktop and mobile builds differ).
4. **Reviewers.** A hosted review bot skipped draft PRs and a connector reviewer was usage-limited. Count two independent non-author seats with live receipts. In the audit, one lane had only one live independent seat and correctly stayed a draft until a second seat was assigned.
5. **Git.** Confirm authenticated repository access and a real write receipt on an evidence or PR branch.

## Receipt

Report the matrix rows Reviewers, Runtime, Host execution, Capture, and Git.
