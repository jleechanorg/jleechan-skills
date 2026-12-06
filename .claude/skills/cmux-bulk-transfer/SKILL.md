---
name: cmux-bulk-transfer
description: Bulk-transfer active or quota-blocked cmux workspace/surface work between Mac and Linux (default Mac to Linux for all workspaces above pinned P1, or Linux back to Mac), salvage/push all unpushed edits, enforce single-writer ownership, verify verbatim 2-3 sentence coder receipts, publish /nextsteps, and optionally overflow pure coding to /dot and /instinct.
---

# cmux-bulk-transfer — Bidirectional Fleet Transfer (Mac ↔ Linux + Cloud Overflow)

Four phases, strictly in order:
**0 DUAL-HOST AUDIT (read-only, parallel) → 1 SALVAGE & PUSH (zero stranded work) → 2 SINGLE-WRITER TRANSFER & PROOF (verbatim receipts) → 3 `/nextsteps` & OFFLINE VERDICT**.

Composes [cmux-bulk-read](../cmux-bulk-read/SKILL.md), [linux-mirror](../linux-mirror/SKILL.md), [mac-mirror](../mac-mirror/SKILL.md), [conversation-history-sparse](../conversation-history-sparse/SKILL.md), [nextsteps](../nextsteps/SKILL.md), [dot](../dot/SKILL.md), and [instinct](../instinct/SKILL.md). Never duplicate their mechanics here — point to the canonical skill and own fleet orchestration, deduplication, salvage, and proof gates.

## Configuration and defaults

Resolve peer hosts and paths from `docs/portability-env-vars.md` (never hardcode personal hosts, accounts, or home directories):

- `LINUX_REMOTE_HOST` — SSH alias of the companion Linux host (required for Linux transfers; e.g., `mylinux`).
- `MAC_REMOTE_HOST` — SSH alias of the companion macOS host (required for Linux → Mac transfers; e.g., `mymac`).
- `ROADMAP_DIR` — durable roadmap repository (`$HOME/roadmap` when present as a git repo; skip roadmap steps if absent).
- `DISKM_SCRATCH` — resolved on each host via `diskm scratch-dir`.

Scope and direction defaults:

- **Default direction**: **Mac → Linux** (`--to linux`). Pass `--to mac` (or `back to mac`) for **Linux → Mac**.
- **Default scope**: every `cmux` workspace **above pinned `------ P1`**, resolved mechanically by sidebar `index < P1.index` via `cmux workspace list --json` (never guessed by title; see `cmux-bulk-read` Step 0). Override explicitly when asked (`--scope "above P2"`, `--workspaces ...`, `--all-linux`).
- **Optional cloud overflow** (`--with-cloud` or when requested / when the target host is near capacity): spread non-overlapping pure-coding tracks across configured `/dot` accounts and `/instinct` while remote host workers continue driving the remaining lanes.

## Phase 0 — Dual-host read-only audit (parallel shards)

Run both sides in parallel before mutating any git repo, tmux session, or peer channel:

1. **Mac side (`cmux-bulk-read` Steps 0–2)**:
   - Resolve `scope.txt` mechanically (`index < P1.index` by default) and echo the resolved workspace titles back to the operator.
   - Run the two-sample no-mutation sweep (`scan.py --readonly`, 20s wait, `GH_REPO=<owner/repo> scan.py --with-gh --readonly`) plus deep two-sample `cmux capture-pane --scrollback --lines 10000` for every surface with `total_words > captured_words`.
   - Fan out balanced parallel read-only shards (by line count, cheapest capable tier) covering 100% of every buffer.
   - For bare shells, newly opened panes, or quota-walled surfaces with sparse context, run read-only `/history` (`python3 "${CLAUDE_HOME:-$HOME/.claude}/scripts/history_search.py"`) against that worktree's cwd plus read-only `git status`/`branch -vv`/`log` and live `gh pr view -R <owner/repo>`.
   - **Sibling-coordinator check (mandatory)**: Also check all currently live agent surfaces across the scoped workspaces (including panes opened after the initial sweep) so active local owners are accounted for before launching anything.

2. **Linux side (`$LINUX_REMOTE_HOST` read-only shard, in parallel with Mac shards)**:
   - Measure fresh resources: `top -bn2 -d1 | grep "%Cpu" | tail -1`, `free -h`, `df -h "$(diskm scratch-dir)" "$HOME"`.
   - Take a two-sample `tmux` audit (20s apart) across all live sessions/panes (`tmux list-panes -a`), inspect CLI quota state (Codex vs `agy` vs Claude), and inspect git dirty/unpushed status across recent checkouts under `$(diskm scratch-dir)` and `$HOME/.worktrees/`.
   - For **Linux → Mac (`--to mac`)**: this Linux inventory IS the source scope — enumerate every running or stalled Linux tmux session, its checkout path, branch, HEAD SHA, dirty files, unpushed commits, and active subagent/swarm worktrees before standing anything down.

## Phase 1 — Salvage and push every unpushed or dirty change first

Never transfer a lane or declare "safe to go offline" while local commits or uncommitted edits exist only on one machine.

1. **Check every in-scope worktree AND scratch checkout on BOTH hosts**:
   - **Verify real remote URL first**: scratch clones sometimes have `origin` pointing to a local filesystem path instead of the upstream Git host. Run `git remote get-url origin` and confirm it targets the real remote before calling work pushed.
   - **Clean committed branches ahead of remote**: push exact HEAD to `origin/<branch>` and verify `git ls-remote` matches.
   - **Dirty uncommitted edits on halted/quota-blocked checkouts**: preserve them without mutating an active PR head or mixing transient artifacts (`*.log`, `*.tar`, `.DS_Store`, `*.gd.uid`). Either open a clean docs-only Draft PR from a fresh worktree off `origin/main` (when the edits are ready docs/specs) or commit tracked edits onto a dedicated remote salvage branch `wip/<slug>-salvage-YYYYMMDD` and verify the push on the remote, then restore the checkout cleanly.
   - **Unpushed roadmap reports / Scratch deliverables**: when `$ROADMAP_DIR` is configured, copy completed Markdown reports and publish cleanly to the roadmap repository's `origin/main` via a clean detached worktree using expected-head push without touching unrelated dirty files.

## Phase 2 — Single-writer ownership matrix and transfer launch

Build one explicit ownership table before spawning any remote session. Every in-scope track gets **at most one active writer**.

1. **Never duplicate an existing healthy owner**:
   - Keep already-proven remote mirrors running as-is (verify their live receipt/pane first; never spawn a second mirror on the same branch/PR).
   - Keep host-bound Mac work on Mac (iOS Simulator, `xcodebuild`/TestFlight, physical device/2FA, Keychain-only flows) and note explicitly in the offline verdict that it pauses if the Mac sleeps.
   - For **Linux → Mac (`--to mac`)**: confirm any active Linux writer has committed/pushed its work and stood down (or cleanly transfer ownership via `mac-mirror/SKILL.md` into a Mac `cmux` workspace / tmux session) before starting the Mac writer.

2. **Target host admission and CLI selection**:
   - Check fresh target CPU idle and available RAM (`<10%` CPU idle → start NONE on that host; `<25%` → cap concurrency and overflow pure coding to `/dot` / `/instinct`).
   - Prefer the source CLI when healthy; when the source CLI is quota-walled on both hosts (e.g., Codex usage limit), explicitly substitute a verified unblocked CLI (such as `agy --model gemini-4-hydrogen-high`) and state the substitution in the report.
   - **Linux `agy` GNOME Keyring auth rule (mandatory)**: When launching `agy` over SSH into Linux `tmux`, always strip SSH environment variables before `agy` (resolving `agy` via `command -v agy`):
     ```bash
     AGY_BIN=$(command -v agy) || { echo "ERROR: agy not found on PATH" >&2; exit 127; }
     env -u SSH_CLIENT -u SSH_CONNECTION -u SSH_TTY \
       DISKM_SCRATCH="$SCRATCH_ROOT" \
       "$AGY_BIN" --dangerously-skip-permissions \
       --model gemini-4-hydrogen-high --log-file "$OUT_DIR/agy-cli.log" \
       --prompt-interactive="$CONTEXT"
     ```
     Without `-u SSH_CLIENT -u SSH_CONNECTION -u SSH_TTY`, Linux `agy` ignores GNOME Keyring and stalls on an interactive OAuth login prompt.
   - **Per-lane isolated receipt path**: Host startup files (`~/.bashrc`) can reset `CLAUDE_CODE_TMPDIR` to a shared scratch tmp directory. Pass an explicit, unique absolute path inside each lane's `diskm scratch-dir <purpose>/<lane>` directory for both `first-action` and `receipt.txt` (do not rely on `$CLAUDE_CODE_TMPDIR/receipt.txt`) so concurrent lanes cannot overwrite each other's receipts.
   - Preserve `remain-on-exit on` on every created tmux session and pass the prompt via base64-encoded argv (never raw `send-keys` into a booting shell).

3. **Optional cloud overflow (`/dot` + `/instinct`)**:
   - When spreading pure-coding tracks across configured `/dot` accounts (`~/.config/dot/config.json`) and `/instinct`:
     - Inspect all configured Dot accounts first (`read` / health check). Serialize calls per profile; distinct profiles may run in parallel with `DOT_ROTATE_ON_LIMIT=0`.
     - Follow `dot/transport.md` peer-draft policy on `DOT_DRAFT_PRESENT` (wait 30s, `submit-draft` if unchanged, then `send-once`) and rotate to the next eligible backup account if a send remains unverified after readback.
     - Use plain paragraphs (no line-leading `-` / `*` / `1)` markers) with sender identity prefix for Dot, and `--dry-run` before `send` for Instinct.
     - Include an explicit **exclusion list** in every Dot and Instinct brief naming all PRs/branches owned by Linux, Mac, and sibling cloud peers so zero duplicate writers exist.

## Phase 3 — Verbatim receipt and first-action proof gate (mandatory)

`tmux new-session`, `READY`, or `DOT_SENT_VERIFIED` alone does not prove remote execution started. Before confirming transfer completion or `SAFE TO GO OFFLINE: YES`:

1. For **every** remote lane (both newly launched and already-running coordinated mirrors), read back independently:
   - The coder's **2–3 sentence receipt verbatim**, labeled with host, CLI/model, tmux session, dispatch marker, and observation time.
   - Independent proof of its **first task-specific action** (live `first-action` artifact, `gh`, `git`, `curl`, `bq`, or test output in the lane's pane or transcript, and live `dead=0` process state).
2. Flag any lane that failed to sign in (e.g., OAuth prompt), exited (`dead=1`), hit quota, or produced no first action as `UNCONFIRMED` or `BLOCKED` — never fold it into a blanket "all started" claim.

## Phase 4 — `/nextsteps` publication and offline verdict

1. Run `/nextsteps` (default lean mode: independent nextsteps `.md` doc with TOC + bead via `br` + learnings + daily activity) and publish a **self-contained roadmap doc categorized by `cmux` workspace and surface** (`$ROADMAP_DIR/nextsteps-cmux-transfer-<YYYY-MM-DD>.md`, or appended dated section) directly to `$ROADMAP_DIR`'s `origin/main` when configured:
   - **Mandatory per-workspace / per-surface structure**: include one `## <workspace name>` section per in-scope workspace (in sidebar index order), with a `### <surface title> (<cli>)` subsection per surface containing:
     - `worktree` / `cwd`, `repo`, `branch`, and exact `HEAD` SHA
     - PR URL + stage + CI status
     - Remote mirror session + attach command (`ssh -t <host> "tmux attach -t <session>"`)
     - Cloud peer owner (`/dot` account or `/instinct`)
     - Exact next action to Stage 5
     - Explicit human-only gates
   - Keep every subsection completely self-contained so a cold reader or restored `agyc` pane never needs chat scrollback.
2. **Reconnect / Return-from-Offline Sync** (when returning online or recovering exited local panes):
   - Re-enumerate fresh `cmux` refs first (`cmux-cli-restore` Trap 12; never reuse pre-offline workspace or surface refs).
   - Restore exited `agy` panes with `agyc`, leaving active panes untouched.
   - Coordinate with `/instinct` and all configured `/dot` accounts to capture what they drove offline.
   - Steer each restored pane to sync with its remote `/lm` (`linux-mirror`) worker and the workspace/surface roadmap doc without creating duplicate writers.
3. Close the turn with:
   - Explicit **`SAFE TO GO OFFLINE: YES | NO`** verdict (naming any host-bound local lanes that pause on sleep and any unconfirmed mirror).
   - Complete **Mac ↔ Linux ↔ Cloud ownership map** with zero duplicate writers, attach commands (`ssh -t <host> "tmux attach -t <session>"`), and **verbatim 2–3 sentence receipts** per lane.
   - Complete **Pushed / salvaged artifacts** list (PR URLs, remote branches, exact SHAs).
   - Full **Dot account report** (every configured account's status, attempt, outcome, receipt) + **Instinct delivery receipt** (`rowid`, `is_delivered=1`) + **Turn Receipt** when cloud handoffs ran.
   - **`## What Was Done`** and **`## What to Review as a Human`** (human-only approvals/decisions only).
