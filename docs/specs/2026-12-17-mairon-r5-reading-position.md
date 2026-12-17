# Mairon R5: conversation convergence and reading position

## Outcome

As a reader, I can stay on older Messages while a new row arrives or a pending row settles. An explicit send or lane selection can still take me to the latest row, and loading older rows restores the original reading anchor when I have not intervened. As a user awaiting a reply, I want R5 status to reflect the matching turn and relay revision, and Saved history to ignore an older overlapping desktop result.

## Non-goals

No new-messages pill, blank-transcript fix, live Saved-feed projection or App Store/TestFlight work. No replacement of the existing focused-composer refresh guard or browser shortcuts. Host/device rollout and live acceptance are separate.

## Acceptance and mock

- Older iOS row stays visible when an incoming row arrives; the new row still appears exactly once at the end. The reader's own send reaches latest.
- Focused input, typed draft, keyboard and a visible reading row survive a same-lane refresh. Older-page anchor applies once and cannot override a newer gesture.
- R5 turn/relay identity remains exact, and stale overlapping Saved refreshes cannot overwrite current desktop results. Run focused tests and exact contract CI after reconciliation.
- No new surface to mock: the evidence is the same existing transcript captured before and after the update, at the same frozen visible row.

## Proof and risk

Run Swift package checks, exact native fixture proof and contract CI. Compare matching device/runtime and synthesized data; preserve historical SHA provenance when a screenshot predates the current merge. Report unsupported OS versions, live device, and unrelated scoped PRs as unverified. Main is merged into the published draft without rewriting history; verify current target and downstream custody before merging.
