---
name: lm
description: Mirror the current branch to Linux and continue with the same CLI that invoked /lm. Codex callers use Codex on Linux.
---

## Choose the mode

Before any handoff, judge which mode fits. This is the model's judgement on the live task, not a keyword rule. The invoking agent or subagent decides.

1. **Remote-exec (keep the session here).** The session, its context and its reasoning stay local; only the heavy commands run on the Linux host over ssh (builds, tests, Godot/xvfb, ffmpeg, image processing, generation), using [linux-remote](../linux-remote/SKILL.md) for transport and response proof. Sync inputs over. Pull back the results the task needs; large ones (videos, frame dumps, builds) go through the evidence route the repo already uses (a verified 7-day GCS bucket, or rsync into a leased scratch dir) rather than being dropped. Fits when the local cost is the commands rather than the agent session, when the lane holds useful context it would lose, or when the work is short.
2. **Full handoff: follow [/linux-mirror](../linux-mirror/SKILL.md).** Mirror the branch and start the same CLI coder on Linux in tmux, as described below. Fits when the lane must outlive this session, when the session itself is the local burden, or when the work is long and mostly remote. Always use full handoff when this machine is about to go offline or lose network (sleep, travel, shutdown): remote-exec dies with the local session. A full handoff does not move the live conversation; it starts a new session on Linux. So before going offline, push all committed work and write the handoff briefing to carry everything the new session needs: the goal, what is done, the exact next action, open decisions and who owns each lane.

Example (operator, 2026-12-20): a full handoff restarts each lane as a new session and loses its context, and the CPU cost was the commands the lanes ran, not the sessions, so remote-exec was the right call.

Both modes keep the existing rules: resource admission on the remote host, scratch dirs via `diskm` on that host, no secrets in argv, and host + checkout + commit recorded for every remote run. The same-CLI and pickup-verification rules below apply to full handoff only.

For full handoff, read [linux-mirror](../linux-mirror/SKILL.md) completely and follow it with the user's arguments as data.

**By default, the same CLI must run on Linux.** Set `AGENT_CLI` from the live caller. Codex uses `codex`, Claude Code uses `claude` with the selected profile, Pi uses `pi`, and Antigravity uses `agy`. Apply this to new sessions, resumed sessions and follow-ups.

Verify the actual Linux process and its session or transcript, then confirm the worker's first task-specific action using the linked workflow. A tmux label, a shell command over SSH or an idle prompt alone cannot prove pickup.

For /lm, only an explicit user choice overrides the same-CLI default. If the expected CLI is missing, signed out, quota-limited or different from the existing worker, preserve the session and report the blocker. Do not substitute another CLI or start a second writer.
