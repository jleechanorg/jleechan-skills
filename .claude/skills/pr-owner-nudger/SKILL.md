---
name: pr-owner-nudger
description: "Operate the headless PR-owner nudger: one-time scheduler setup, enrolling Codex or agy PR owners, starting the first tick, independent Stage 5 verification, and retiring rounds."
---

# Headless PR-Owner Nudger

Enroll, kick, verify, and retire headless Codex or `agy` PR-owner sessions using the nudger scripts and reference runbook in `docs/pr-owner-nudger.md` inside the `jleechan-skills` source checkout (or an extracted `pr-owner-nudger.tar` seat workspace).

## Locating the nudger files

Keep the scripts where they live in the `jleechan-skills` repository (`scripts/pr_owner_nudger.py`, `scripts/pr_nudger_routes.py`, `scripts/pr_nudger_intake.py`, `scripts/pr_nudger_discovery.py`, `scripts/pr_nudger_round.py`, `scripts/render_pr_owner_nudger.py`, `scripts/run_pr_owner_nudger.sh`), along with `docs/pr-owner-nudger.md`, `launchd/org.prw.pr-owner-nudger.plist.template`, and `systemd/pr-owner-nudger.{service,timer}.template`.

When running from another repository after installing skills alone, resolve the `jleechan-skills` source checkout (or the extracted seat archive described in `docs/pr-owner-nudger.md`) first; if those files are not present locally, report the missing nudger source directory and stop rather than inventing scripts.

## Resolve and verify the live scheduler

Follow the [manager’s explicit nudge policy](../pr-workflow-manager/SKILL.md). Inspect installed launchd or systemd units for their actual `--config`, `--apply` and lane names. A disabled default config says nothing about other lanes. Check all configured lanes, including known configs without an active unit, for the selected PRs before making changes. For `--stop`, set `CONFIG` to the verified absolute path of each matching config and run only step 6 for its selected targets. Return even if none matched. Never enable or kick on stop.

Reuse an enrollment only when its host, scope, checkout, profile and deadline still match. Preserve its state and profile. If the owner is already working, go straight to independent verification. Never start a second writer. If enabling or kicking would wake unrelated targets, use a dedicated lane with its own config, state and profiles for the selected PRs only. Retire a superseded enrollment and verify its writer has stopped before moving it. Leave unrelated targets and schedules intact.

Set `CONFIG` to the lane's absolute config path and `LANE` to the name in `org.prw.<name>` (launchd) or `<name>.service` (systemd). For a new lane, start disabled with a fresh absolute `state_dir` in `$CONFIG` and set `PROFILES` to a dedicated absolute profiles directory. For an existing lane preserve its state and set `PROFILES` to its profiles directory.

## One-time scheduler install

From the `jleechan-skills` source root (or seat archive), set `OUTPUT` to a dedicated directory and render each new 10-minute scheduler with `--config "$CONFIG" --name "$LANE" --output "$OUTPUT"`. Keep setup observe-only until step 4:

- **macOS (`launchd`):** render `launchd/org.prw.pr-owner-nudger.plist.template` with `scripts/render_pr_owner_nudger.py launchd`, lint with `plutil -lint`, and bootstrap into `~/Library/LaunchAgents/`. The template sets `ProcessType` to `Interactive` so `launchd` does not throttle `cmux` inventory calls into timeouts.
- **Linux (`systemd` user timer):** render `systemd/pr-owner-nudger.service.template` and `systemd/pr-owner-nudger.timer.template` with `scripts/render_pr_owner_nudger.py systemd`, verify with `systemd-analyze --user verify`, install into `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user`, and enable and start the timer with `systemctl --user enable --now "$LANE.timer"`. Requires lingering for logged-out ticks.

Full copy-paste install, check, release-link, and reconciliation commands live in `docs/pr-owner-nudger.md`.

## Round runbook

Run these commands from the resolved `jleechan-skills` source root (or seat workspace):

1. **Dedicated checkout:** verify each dedicated checkout is clean, on the PR head branch and at its current GitHub head SHA before enrollment.
2. **Write per-PR scope:** capture the PR's `/ironclad` exit criteria and proof expectations in a temporary scope file.
3. **Enroll only if no matching enrollment exists:** run `scripts/pr_nudger_round.py` with the remaining authorized hours to write the profile (`AGENTS.md` and `scope.md`), deadline wrapper and managed enrollment:
   ```bash
   python3 scripts/pr_nudger_round.py --config "$CONFIG" enroll \
     --repo <owner/repo> --pr <N> --cwd <checkout> \
     --profiles-dir "$PROFILES" --hours <hours> --scope-file <scope.md>
   ```
   `--cli` and `--model` both inherit from the calling agent, so the PR owner runs as the agent
   that dispatched it: the caller's model comes from `PR_NUDGER_MODEL`, `PI_MODEL`,
   `CLAUDEWA_MODEL`, `CLAUDE_MODEL`, `CODEX_MODEL`, `AGY_MODEL` or `GEMINI_MODEL`, and its family
   chooses the CLI (`gemini-*` → `agy`, Claude-family `claude*`/`opus*`/`sonnet*`/`haiku*` have no
   enrolled CLI and fall back to `agy` + `gemini-4-hydrogen-high` when inherited, else `codex`).
   An explicit `--model` without `--cli` derives the CLI (and refuses Claude-family models unless
   `--cli` is passed); an explicit `--cli` keeps the caller model only when it fits, else `agy`
   falls back to `gemini-4-hydrogen-high` and `codex` refuses. Both flags given are used as-is.

   Pass `--headless-only` when enrolling on a headless host without `cmux` (such as Linux). For `agy`, bootstrap runs in print mode (`-p ... --output-format stream-json --model <model> --dangerously-skip-permissions`) and binds `conversation_id` from the final `{"event":"result"}` line; later wakes resume with `--conversation <id> -p` with `--add-dir <profile>` and the per-PR scope included in the wake prompt.
4. **First tick:** for an explicit nudge, verify scope, deadline, enrollment and clean live head before dispatch. Maintain exclusive control of lane membership through activation and kick. If other writers can change membership during this window, use a dedicated lane as above.

   Under `pr_owner_nudger.config_lock`, reload the selected config with `pr_nudger_round.load`. Recheck all targets and owners against the requested scope on that fresh read. If membership drifted or an unrelated owner could wake, leave the config untouched, release the lock and repeat lane selection. Otherwise set `"enabled": true`, clear `observe_only` only for explicitly renewed matching targets, and persist with `pr_owner_nudger.save_config`. Release the lock before starting the scheduler.

   If needed, render with the same flags plus `--apply` and install the selected unit. Reload changed units with launchd bootout/bootstrap or systemd daemon-reload. For an inactive Linux timer, run `systemctl --user enable --now "$LANE.timer"` and verify it is active. Verify the loaded unit, current membership and head before kicking. On drift, repeat selection without kicking.
   ```bash
   python3 scripts/pr_nudger_round.py --config "$CONFIG" retry-now --name "$LANE" --repo <owner/repo> --pr <N> --kick
   ```

   Verify the dispatch receipt and actual owner tool activity. For failed pickup, check the existing owner and deadline before recovery within scope. A scheduled tick or bootstrap acknowledgment alone does not prove work or readiness.
5. **Independent Stage 5 verification:** keep this session read-only on the PR branch as the independent verifier. Before counting Stage 5 `FINAL_READY`, verify directly against GitHub and the artifacts:
   - head SHA matches the verified commit;
   - where the repository opts into visible stages, the `stage:5-final-approval` label and `## PR Stage` / `## Execution Record` agree;
   - required checks pass on the current head;
   - no unreviewed code changes landed since the tested commit;
   - base-vs-head proof is read directly from its published artifact.
6. **Retire:** on `--stop`, round end or verified readiness, return only the selected existing target to observe-only in its actual config. This stops future wakes. Check any running owner separately and respect the stop. Merge remains a separate operator decision.
   ```bash
   python3 scripts/pr_nudger_round.py --config "$CONFIG" retire --repo <owner/repo> --pr <N>
   ```
