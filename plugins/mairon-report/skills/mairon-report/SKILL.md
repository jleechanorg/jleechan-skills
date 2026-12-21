---
name: mairon-report
description: Use when generating the hourly Mairon project scorecard, dev-velocity recap, constraint audit, and Needs Review block across jleechanorg repos and assistants.
---
# Mairon Report (`/mairon-report`)

Generate the hourly project scorecard, dev-velocity recap, constraint audit, and `Needs Review` block across all active `jleechanorg` repositories and assistants. All timestamps must be reported in Pacific Time (`America/Los_Angeles`, PT).

## 1. Read-Only Discovery
- Discover active `jleechanorg` repositories with commits or PRs in the last 24h (`worldarchitect.ai`, `worldai_frontend`, `worldai_2d`, `ai_pet`, `play-along`, `mairon`, `jleechan-skills`, `roadmap`).
- Inspect open PRs, live CI check states, review decisions, independent review comments (`BLOCKED` / `CHANGES_REQUESTED`), and production LOC.
- Inspect active `cmux` workspaces above `------ P1 - skill/ext` (`release`, `disk`, `payments`, `world`, `2d`, `pet`, `signed out`) via read-only screen tails (`cmux read-screen --surface <id> --lines 25`). Never type into worker surfaces above P1 during a report pass.
- **Pre-post PR merge-state re-read (mandatory):** Immediately before posting, re-read live `state`/`mergedAt` of every PR listed in the scorecard and `Needs Review` block so no already-merged PR is reported as open.

## 2. Four Active-State Project & Worker Scorecard
Lead with a markdown table covering every active lane using one of the exact state labels:
- **`DONE`** — include commit SHA, PR URL, or live proof.
- **`ON TRACK`** — include explicit PT completion ETA. Never label a PR or lane `ON TRACK` while it has any open independent `BLOCKED`, `CHANGES_REQUESTED`, or failing required CI checks.
- **`QUEUED`** — name the next seat and PT ETA.
- **`OFF TRACK`** — include exact verified blocker (failing checks, `BLOCKED`/`CHANGES_REQUESTED`, stalled surface, or design question) and owner.

`PAUSED (by design)` is the sole exception for Claude Duet, which must be left
untouched. It is not an active-state label.

Lanes to cover: WorldAI Portrait Gen, WorldAI Backend Staging Cert, iOS 1.0.11, WorldAI Payments, WorldAI Living World, Winglet (`ai_pet`), PlayAlong (`play-along`), `worldai_2d` IsoCore & IsoBattler, Fleet Harness (`jleechan-skills`, `mairon`, policy PRs), and Claude Duet.

## 3. Saturation & Standing Constraints Audit
- Report supervised seats in saturation priority order (`jlc-wa`, `dot-secondary`, `jlc-mini`, `Instinct`, then `Muse`, `Gemini Agent`; confirm `Claude Duet` untouched) and state `X/6` occupancy for all three Dots whenever known (or note if not stated in read-only data).
- Audit standing rules:
  - Direct-to-`main` ONLY (no PRs) on `play-along`, `ai_pet`, `worldai_2d`, and `mairon`.
  - `CLAUDE.md -> AGENTS.md` symlink across repos.
  - Reviewer quorum: Dots and Instinct are two distinct reviewer classes; 2 independent reviewers suffice generally, while WorldAI backend/frontend require two distinct classes only for risky PRs or PRs exceeding 150 production LOC.
  - WorldAI >150 prod LOC merge hold and Stage 5 bypass check.

## 4. Velocity Split (1h & Rolling 8h) + #1 Bottleneck
- **Supervised velocity (Instinct + cloud assistants ONLY):** commits to `main` and PRs merged/opened by `jlc-wa`, `dot-secondary`, `jlc-mini`, `Instinct`, `Muse`, `Gemini Agent`, and `Mairon`. Never include local Mac or Linux `cmux` agent work in supervised totals.
- **Local `cmux` work (excluded from supervised totals):** list separately.
- Call out the single **#1 bottleneck** slowing velocity. Never fabricate counts.

## 5. Mandatory `Needs Review` Block & Expired-ETA Accountability
End every report with a `Needs Review` section listing every open PR awaiting review (`Stage 5`, `CHANGES_REQUESTED`, or fresh green push), every approved green unmerged PR, and every green draft idle >30m formatted as:
`- <repo>#<PR> (<short head SHA>) -> <gate needed> -> <named reviewer/owner> -> <PT ETA or expired status>`

For any expired ETA, state whether it was met and route corrective action to `coord` (or flag directly for the operator when it requires their own words or approval).

## 6. Coordinator Handoff / Execution Notes
- When run by Grok Main (low-quota supervisor mode): delegate the hourly Tailscale heartbeat (`jlc-mini`, `dot-secondary`, `jlc-wa`, `Instinct`, `Muse`, `Gemini Agent`, plus Mac/Ubuntu door connectivity) and off-track steers to Mac `cmux` P0 `coord` in a single combined message.
- When run by Mac `cmux` P0 `coord` (hourly): run the hourly Tailscale heartbeat + report pass directly, surface any blockers requiring the operator's decision, and steer stalled/off-track seats or PRs.
