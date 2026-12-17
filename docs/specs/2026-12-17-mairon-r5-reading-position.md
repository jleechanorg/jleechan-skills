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

## Held older-page review amendments

- An older-page result is authorized only for the initiating thread scope, validated pairing, in-memory store generation, epoch and unchanged earlier cursor. A late result cannot clear a newer transcript or advance its cursor; background forward refresh still owns epoch restart. No stale-result failure banner is published after scope has changed.
- Tapping a quote supersedes an outstanding earlier-page gesture. Its delayed response does not prepend or consume the cursor, and a subsequent explicit Load Earlier can retry. An own-send during a held request keeps the bottom after that prepend; if the reader acts again, no queued scroll restore overrides that newer action.
- Same simulator exact five cases: epoch restart then held response; ordinary prepend with overlapping row once; own send then held prepend; quote location unchanged and explicit retry applies; reader drag wins. Earlier historical tests and the two new review gates remain separate. No live pairing, device, or install claim.
