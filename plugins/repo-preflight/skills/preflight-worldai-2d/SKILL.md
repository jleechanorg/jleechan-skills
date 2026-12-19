---
name: preflight-worldai-2d
description: "Repo-specific Step 0 preflight checklist for worldai_2d: engine version and headless runs, rendered-frame smoke on a graphical host, disposable saves, physical-input proof, and reviewer seats. Run after the general preflight skill."
---

# worldai_2d preflight checklist

Run the general preflight procedure first, then these repo checks. Every row below comes from a live fleet preflight on 2026-12-18; re-verify live rather than citing this page as a receipt.

## Checks

1. **Engine runtime.** Record the engine version and run the focused headless test or fixture at the exact head. Offline gameplay lanes need no web preview, account, database, or emulator; mark those rows N/A with that reason. Pin engine and large-asset versions the lane depends on.
2. **Rendered proof.** Headless runs prove logic, not what the player sees. For HUD, input, or visual claims, smoke-test a rendered frame on a host with a display. A coding runner with no display (a virtual display server that cannot open listening sockets) cannot do this; post the exact-head rendered-frame script on the PR for the authorized graphical execution host and mark REROUTED. Keep separate the isolated scene check and the full-game HUD check when they exercise different paths.
3. **Headless repro does not block the fix.** When a headless fixture already reproduces the defect, fix it now and collect rendered proof afterward with the posted script.
4. **Physical input.** Controller or hardware-input claims need physical input on a graphical host; keyboard checks alone do not prove them.
5. **Disposable state.** Use disposable save slots so a capture never alters shared saves.
6. **Hosted CI capacity.** A hosted run that fails checkout with a disk-full error is a capacity failure, not a product failure; rerun or use another host.
7. **Git.** A private evidence-branch commit through the authenticated repository connector, read back, proves the write path even when shell git cannot read credentials.
8. **Reviewers.** Two non-author internal reviewer seats on different models, each with a completed review at the exact head, satisfied the two-reviewer check. A hosted review bot's remaining quota may not be visible; do not count it without a live result.

## Receipt

Report the matrix rows Reviewers, Engine runtime, Rendered proof, Host execution, Git, plus N/A rows with reasons.
