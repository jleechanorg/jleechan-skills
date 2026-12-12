---
name: cmux-bulk-transfer
description: Move one task or a fleet between Mac and Linux. Preserve work and ownership, verify each destination's first action and current conversation activity, and publish a return handoff. Defaults to Mac workspaces above P1 going to Linux.
---

# cmux-bulk-transfer — Bidirectional Fleet Transfer (Mac ↔ Linux + Cloud Overflow)

Name the source, destination and work to move. Audit both machines, preserve the work, transfer ownership, verify each session, then record how to resume. Examples of operator requests:

- “Move the build workspace to Linux for the next 12 hours. Keep the same CLI, model and reasoning effort.”
- “Bring the two Linux sessions from yesterday’s handoff back to Mac. Leave the other sessions running.”
- “Check whether the transferred sessions are still writing.” For a status request, run the read-only audit and activity check only.

Composes [cmux-bulk-read](../cmux-bulk-read/SKILL.md), [linux-mirror](../linux-mirror/SKILL.md), [mac-mirror](../mac-mirror/SKILL.md), [conversation-history-sparse](../conversation-history-sparse/SKILL.md), [nextsteps](../nextsteps/SKILL.md), [dot](../dot/SKILL.md), and [instinct](../instinct/SKILL.md). Never duplicate their mechanics here — point to the canonical skill and own fleet orchestration, deduplication, salvage, and proof gates.

## The invoking agent drives the transfer

You own the transfer from inventory through recovery and proof. Use `/linux` (`linux-remote`) directly for Linux access and `/lm` (`linux-mirror`) for each Linux mirror. Resolve aliases to their canonical skills when needed. Use `/mac-remote` and `/mac-mirror` for the reverse direction. Parallelize independent surfaces within host capacity and retain control of dispatch, retries and verification.

For Mac-to-Linux transfers, each Mac surface supervises its paired Linux worker while connected. The Linux worker executes the task. The invoking agent checks that each pair follows the [continued-work loop](../linux-mirror/SKILL.md#continued-work) and arranges [monitor coverage](#unattended-follow-through) before disconnect.

**Instinct is CC only.** When authorized, send a concise FYI with the ownership map, progress and blockers. Never ask Instinct to launch, steer, verify, monitor or recover workers. A CC needs no reply and proves only notification. This rule overrides messaging-gateway fallbacks in the composed skills. If direct access fails, try the other configured direct routes, preserve existing owners and queued work, report the exact access blocker and continue independent work. On reconnect, reconcile dispatch markers before retrying.

## Configuration and defaults

Resolve peer hosts and paths from `docs/portability-env-vars.md` (never hardcode personal hosts, accounts, or home directories):

- `LINUX_REMOTE_HOST` — SSH alias of the companion Linux host (required for Linux transfers; e.g., `mylinux`).
- `MAC_REMOTE_HOST` — SSH alias of the companion macOS host (required for Linux → Mac transfers; e.g., `mymac`).
- `ROADMAP_DIR` — durable roadmap repository (`$HOME/roadmap` when present as a git repo; skip roadmap steps if absent).
- `DISKM_SCRATCH` — resolved on each host via `diskm scratch-dir`.

Scope and direction defaults:

- **Default direction**: **Mac → Linux** (`--to linux`). Pass `--to mac` (or `back to mac`) for **Linux → Mac**.
- **Mac source**: default to workspaces above pinned `------ P1` (`index < P1.index` in `cmux workspace list --json`). Follow `cmux-bulk-read` Step 0. Explicit surfaces, workspaces or cutoffs take precedence. If the default divider is missing or ambiguous, resolve the scope before sending anything.
- **Linux source**: match the requested sessions or previous handoff to live tmux panes. Inventory all panes for conflicts. Include unrelated sessions only for an explicit fleet-wide request (`--all-linux`). Resolve missing or ambiguous selections before transferring work.
- **Optional cloud overflow**: use `--with-cloud` or the operator's named coding peers other than Instinct for disjoint coding tasks. A request for independent verification gives the peer a read-only role.
- Record the operator's deadline with date and time zone. Carry forward narrower task limits and approval boundaries. A handoff or retry never restarts the clock.

## Phase 0 — Dual-host read-only audit (parallel shards)

Run both sides in parallel before mutating any git repo, tmux session, or peer channel:

1. **Mac side (`cmux-bulk-read` Steps 0–2)**:
   - Record the selected workspace and surface names in `scope.txt` and echo them to the operator. On return, inspect the Mac for existing owners of the selected Linux tasks.
   - Run the two-sample no-mutation sweep (`scan.py --readonly`, 20s wait, `GH_REPO=<owner/repo> scan.py --with-gh --readonly`) plus deep two-sample `cmux capture-pane --scrollback --lines 10000` for every surface with `total_words > captured_words`.
   - Fan out balanced parallel read-only shards (by line count, cheapest capable tier) covering 100% of every buffer.
   - For bare shells, newly opened panes, or quota-walled surfaces with sparse context, run read-only `/history` (`python3 "${CLAUDE_HOME:-$HOME/.claude}/scripts/history_search.py"`) against that worktree's cwd plus read-only `git status`/`branch -vv`/`log` and live `gh pr view -R <owner/repo>`.
   - **Sibling-coordinator check (mandatory)**: Also check all currently live agent surfaces across the scoped workspaces (including panes opened after the initial sweep) so active local owners are accounted for before launching anything.

2. **Linux side (`$LINUX_REMOTE_HOST` read-only shard, in parallel with Mac shards)**:
   - Measure fresh resources: `top -bn2 -d1 | grep "%Cpu" | tail -1`, `free -h`, `df -h "$(diskm scratch-dir)" "$HOME"`.
   - Take a two-sample `tmux` audit (20s apart) across all live sessions/panes (`tmux list-panes -a`), inspect CLI quota state (Codex vs `agy` vs Claude), and inspect git dirty/unpushed status across recent checkouts under `$(diskm scratch-dir)` and `$HOME/.worktrees/`.
   - For **Linux → Mac (`--to mac`)**, use the full inventory to detect conflicts. Only the selected sessions and their task worktrees enter phase 1. Record each checkout path, branch, HEAD SHA, dirty files, unpushed commits and active child workers.

## Phase 1 — Preserve the selected work

Preserve the source CLI, model and effort unless the operator specifies others. Check the destination launcher, version and existing profile. Verify each distinct configuration with a minimal non-sensitive prompt in the destination interactive profile before asking the source to stop or publishing work. If verification fails, keep the source owner in place. Confirm the response and effective settings in the target session. If quota or login blocks a required setting, report it. Where substitution is authorized, verify and name the alternative. When a destination example hardcodes a different model or relies on defaults, pass the verified selection explicitly using that CLI’s supported flags. Never copy credentials or switch the machine's default account.

Preserve all required task inputs and edits before transferring ownership or declaring the source safe to disconnect.

Match each task to its actual checkout using the repository, PR, branch and head SHA. A terminal can be open in a different checkout. Keep verified destination owners running. For tasks changing hands, ask the departing owner to checkpoint and stop writing before taking the final snapshot. Recheck branch, SHA, status and remote immediately before launch. If anything moved, reconcile with that owner first.

1. **Check every in-scope worktree and scratch checkout on both hosts**:
   - **Verify real remote URL first**: scratch clones sometimes have `origin` pointing to a local filesystem path instead of the upstream Git host. Run `git remote get-url origin` and confirm it targets the real remote before calling work pushed.
   - **Clean committed branches ahead of remote**: push exact HEAD only to the authorized task branch and verify `git ls-remote` matches. Preserve protected branches and stop on divergence.
   - **Dirty or detached work**: inventory staged, unstaged and untracked files. Preserve the source. Publish only authorized task files from an isolated checkout on a dedicated salvage branch, verify the remote SHA and tell the receiver exactly which changes to recover. Exclude credentials, unrelated edits and transient files. If any required input remains local, name it and mark the transfer incomplete.
   - **Unpushed roadmap reports / Scratch deliverables**: when `$ROADMAP_DIR` is configured, copy completed Markdown reports and publish cleanly to the roadmap repository's `origin/main` via a clean detached worktree using expected-head push without touching unrelated dirty files.

2. **Non-Git tasks and supporting files**: for a coordinator, offline benchmark or other task outside Git, use [linux-remote](../linux-remote/SKILL.md) or [mac-remote](../mac-remote/SKILL.md). Send the objective, next action, limits and minimal authorized inputs to dedicated destination Scratch. Verify file counts and digests at both ends. Record the manifest in place of a commit for non-Git tasks. Keep credentials and private conversation logs on their original host.

## Phase 2 — Transfer ownership

Build one row per source surface. Record the task, supervisor, sole writer, destination host and user, tmux session and pane (when used), dispatch marker, original source-relative checkout path (`REL_PATH`), target checkout and output directory.

To find a worker again, run `tmux list-panes -a -F '#{session_name} #{pane_id} #{pane_pid} #{pane_current_path}'` as the destination user on the recorded host. Match session, checkout and assignment across all sessions, including reused mirrors with different names. Map duplicate surfaces to the same owner. Mark shells, browsers and completed tasks without pending work as skipped. Transfer independent tasks in parallel within host capacity.

For each unfinished task, carry the original outcome and an ordered list of remaining authorized actions into the receiving brief. Name the evidence that closes the current step, who accepts its output and what the worker can advance independently. Follow the same supervision steps in reverse for Linux-to-Mac transfers. Keep review-only assignments separate from the implementing owner.

1. **Never duplicate an existing healthy owner**:
   - Keep already-proven remote mirrors running as-is (verify their live receipt/pane first; never spawn a second mirror on the same branch/PR).
   - Keep host-bound Mac work on Mac (iOS Simulator, `xcodebuild`/TestFlight, physical device/2FA, Keychain-only flows) and note explicitly in the offline verdict that it pauses if the Mac sleeps.
   - In either direction, verify the old writer and its write-capable children have stopped and cannot automatically resume when quota resets. Use the destination mirror skill for committed work with the return mapping below. If the integration is missing, report the dependency.
   - On uncertain delivery, locate the original marker and check the queue, transcript and live owner. Reuse a confirmed owner. Retry or return control to the source only after proving non-delivery or confirmed cancellation with no pending or active writer. Otherwise mark the task unconfirmed and keep checking the original dispatch.

   - **Returning a Scratch mirror**: use the actual Scratch checkout for Git checks and publication. For a verified outbound mirror, replace the destination skill’s source `$HOME` path check with the original `REL_PATH` from the handoff. Match the resolved Scratch root, `mirrors/<repository key>/<branch key>/<REL_PATH>`, upstream and branch against the outbound record, including on separately mounted volumes. Use only the verified relative suffix without absolute paths or `..` components. If the mapping is missing or ambiguous, recover it from the original checkout and mirror keys before dispatch. Never move the source just to satisfy a path check.
   - For a returning owner already in the original checkout, fetch the published branch there, confirm the upstream and exact SHA, and fast-forward only a clean, matching branch. Preserve and reconcile divergence first. Reuse the verified session through its remote skill instead of bootstrapping another writer. Repeat pickup checks.

2. **Target host admission and CLI selection**:
   - Measure CPU idle, available RAM, free disk and I/O on both hosts. Below 10% idle, start no new work on that host. From 10% to below 25% idle limit concurrency and use only authorized overflow.
   - Use the configuration verified before preservation. Recheck effective settings on resume.
   - **Linux `agy` GNOME Keyring auth rule (mandatory)**: Use the verified `target_model` and `target_effort` shell variables. When launching `agy` over SSH into Linux `tmux`, strip SSH environment variables before `agy`:
     ```bash
     AGY_BIN=$(command -v agy) || { echo "ERROR: agy not found on PATH" >&2; exit 127; }
     env -u SSH_CLIENT -u SSH_CONNECTION -u SSH_TTY \
       DISKM_SCRATCH="$SCRATCH_ROOT" \
       "$AGY_BIN" --dangerously-skip-permissions \
       --model "${target_model:?verified model required}" --effort "${target_effort:?verified effort required}" \
       --log-file "$OUT_DIR/agy-cli.log" \
       --prompt-interactive="$CONTEXT"
     ```
     Without `-u SSH_CLIENT -u SSH_CONNECTION -u SSH_TTY`, Linux `agy` ignores GNOME Keyring and stalls on an interactive OAuth login prompt.
   - **Per-lane isolated receipt path**: Host startup files (`~/.bashrc`) can reset `CLAUDE_CODE_TMPDIR` to a shared scratch tmp directory. Pass an explicit, unique absolute path inside each lane's `diskm scratch-dir <purpose>/<lane>` directory for both `first-action` and `receipt.txt` (do not rely on `$CLAUDE_CODE_TMPDIR/receipt.txt`) so concurrent lanes cannot overwrite each other's receipts.
   - Preserve `remain-on-exit on` on every created tmux session and pass the prompt via base64-encoded argv (never raw `send-keys` into a booting shell).

3. **Optional cloud overflow (`/dot`) and status CC**:
   - When spreading pure-coding tracks across configured `/dot` accounts (`~/.config/dot/config.json`):
     - Inspect all configured Dot accounts first (`read` / health check). Serialize calls per profile; distinct profiles may run in parallel with `DOT_ROTATE_ON_LIMIT=0`.
     - Follow `dot/transport.md` for peer drafts and delivery recovery. Resolve uncertain delivery before assigning another writer.
     - Use plain paragraphs (no line-leading `-` / `*` / `1)` markers) with sender identity prefix for Dot.
     - Include an explicit **exclusion list** in every Dot brief naming all PRs/branches owned by Linux, Mac, and sibling cloud peers so zero duplicate writers exist.

Send an authorized Instinct CC separately using `--dry-run` before `send`. Record the delivery receipt separately from worker pickup.

## Phase 3 — Verify pickup and current activity

`tmux new-session`, `READY`, or `DOT_SENT_VERIFIED` alone does not prove remote execution started. Before confirming transfer completion or `SAFE TO GO OFFLINE: YES`:

1. For **every** remote lane (both newly launched and already-running coordinated mirrors), read back independently:
   - The coder's **2–3 sentence receipt verbatim**, labeled with host, CLI/model, tmux session, dispatch marker, and observation time.
   - Independent proof of its **first task-specific action** from a fresh artifact or tool result. For a terminal, verify the foreground process and live pane (`dead=0` for tmux). For a cloud peer, match the reply to the recipient, thread and marker, then independently inspect the resulting artifact or job.
2. Flag any lane that failed to sign in (e.g., OAuth prompt), exited (`dead=1`), hit quota, or produced no first action as `UNCONFIRMED` or `BLOCKED` — never fold it into a blanket "all started" claim.

For each terminal, match the marker to its live pane, foreground process, session ID and transcript. Read the actual model and reasoning effort from the turn metadata. Sample the fleet twice, 20–30 seconds apart. Record local observation times, byte change and latest assistant/tool timestamps. Inspect new events for work on the assigned task. A spinner, echoed prompt or bookkeeping write alone proves no progress.

Report the Mac and Linux sides separately for each pair. Include the last task action and time on each host, the next owner and any blocker. Distinguish pickup from current activity. Use **writing** for fresh task events, **waiting** for an observed job or monitor, **turn finished** for a completion event, **blocked** for a confirmed obstacle and **unconfirmed** when evidence is missing. A quiet interval alone cannot establish a stall. Check finished turns against the requested outcome and record outstanding work. For peers without transcript access, use the available independent task artifact and mark conversation activity unconfirmed.

For Linux Codex sessions, run `python3 scripts/linux_worker_status.py SESSION [SESSION ...]` from the skills checkout on Linux or stream the script over SSH to `python3 -` with the selected session names. Compare two JSONL samples. The script matches the open CLI transcript by checkout and reports the last assistant sentence and tool time separately. Model and effort describe the latest turn, which may be newer than the quoted message. Inspect the full message when punctuation or Markdown splits a sentence. Resolve missing or ambiguous matches from the live pane. Keep the output private.

For independent confirmation, use a separate read-only agent or an authorized verifier other than Instinct. Give the verifier the session map and request a separate timed check. Compare the reply with the destination evidence and report discrepancies. Keep the peer read-only unless explicitly assigned work.

### Unattended follow-through

For an authorized unattended run, assign one surviving monitor per task or a shared fleet monitor. Verify it can inspect the destination and deliver a scoped follow-up. Record its last observed check, next wake, deadline and delivery route alongside the owner. Check actual pickup after a nudge. A monitor on a sleeping source cannot cover the fleet.

At each check compare deliverables with the previous snapshot. Apply the [parent outcome check](../linux-remote/SKILL.md#lightweight-caller-remote-execution-owner) to distinguish completed assignments from unfinished goals. Route the next concrete action to the sole owner. If progress still fails after a targeted follow-up, diagnose delivery, access, scope or ownership and recover directly through the destination skill. Confirm release before reassignment. On return, report what changed during the interval, remaining gates and any unexplained gaps. Attribute parent turns, background jobs and peer work separately.

## Phase 4 — `/nextsteps` publication and offline verdict

1. Run `/nextsteps`. When configured, publish `$ROADMAP_DIR/nextsteps-cmux-transfer-<YYYY-MM-DD>.md` under the roadmap repo's publication rules. Otherwise return the same record in chat. Include each ownership row, pickup receipt, activity sample, deadline and outstanding dependency. Order Linux sources by session and pane when no sidebar mapping exists.
   - Use `## <workspace or session>` and `### <surface or pane> (<cli>)` in source order. Include:
     - Working directory, output path and repository, branch and exact SHA or input manifest
     - PR URL, stage and CI status when applicable
     - Destination session and reconnect instructions (for tmux, `ssh -t <host> "tmux attach -t <session>"`)
     - Cloud peer owner if used
     - Next action toward the requested outcome, including Stage 5 for applicable PRs
     - Explicit human-only gates
   - Keep every subsection completely self-contained so a cold reader or restored `agyc` pane never needs chat scrollback.
2. **Reconnect / Return-from-Offline Sync** (when returning online or recovering exited local panes):
   - Re-enumerate fresh `cmux` refs first (`cmux-cli-restore` Trap 12; never reuse pre-offline workspace or surface refs).
   - Check participating peers for work completed offline. Reconcile the destination's latest published SHA and outstanding edits. Keep the current writer until a return transfer is requested.
   - For a return transfer, repeat phases 0–3 with hosts reversed. Reuse the original CLI and verified session identity where available. Leave active panes untouched and update the ownership record after pickup.
3. Close the turn with:
   - Report **`SAFE TO GO OFFLINE: YES`** only when required work is preserved and each unfinished task has one verified owner able to continue without the departing host. For supervised unattended work, verify monitor coverage too. Otherwise report **`SAFE TO GO OFFLINE: NO`** and name the affected tasks and recovery steps.
   - Complete **Mac ↔ Linux ↔ Cloud ownership map** with zero duplicate writers, attach commands (`ssh -t <host> "tmux attach -t <session>"`), and **verbatim 2–3 sentence receipts** per lane.
   - Complete **Pushed / salvaged artifacts** list (PR URLs, remote branches, exact SHAs).
   - Full **Dot account report** (every configured account's status, attempt, outcome, receipt) + **Instinct CC receipt if sent** (`rowid`, `is_delivered=1`) + **Turn Receipt** when cloud handoffs ran.
   - **`## What Was Done`** and **`## What to Review as a Human`** (human-only approvals/decisions only).
