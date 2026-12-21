---
name: scratch-space
description: Single source of truth for agent scratch, temporary files, disposable builds, and evidence paths across macOS and Linux. Use whenever an agent, skill, or workflow needs a scratch directory, temporary file path, build output folder, or evidence directory instead of hardcoding /tmp or OS-specific mountpoints.
---

# Scratch Space (`/scratch-space`) — Single Source of Truth

## Choose by execution host

On a hosted agent's own isolated cloud computer, skip `diskm` for local work.
Use an isolated checkout in the provider workspace. Create a fresh private
directory there for each run, set `OUTPUT_ROOT` to its absolute path and route
builds, tests and evidence there. Verify the checkout revision and writable
output path before launch. Preserve required evidence before the workspace expires.

The managed-host rules below still apply to commands running on managed Macs
and Linux machines, including through SSH or a remote executor. Missing
`diskm` or a failed lease on a managed host does not grant a cloud exception.

## Managed hosts

Do **not** hardcode `/tmp/...`, `/private/tmp/...`, `/Volumes/diskm-scratch`, or `~/Scratch` across individual skills, prompts, or agent instruction files.

All temporary, disposable build, test scratch, and evidence paths resolve dynamically through **one canonical interface** backed by `diskm` (`~/.config/disk-magician/config.json`) and exported by default in all shell/agent environments via `$DISKM_SCRATCH` and `$CLAUDE_CODE_TMPDIR`:

0. **Default Environment Variables (Pre-exported in `~/.zshenv`, `~/.bashrc`, `~/.profile`, and `~/.claude/settings.json`)**
   - `DISKM_SCRATCH`: Pre-set to the host's active Scratch volume (`/Volumes/diskm-scratch` on macOS, `~/Scratch` / `${HOME}/Scratch` on Linux).
   - `CLAUDE_CODE_TMPDIR`: Pre-set to `${DISKM_SCRATCH}/tmp` so Claude Code task scratchpads (`claude-*`) use the Scratch volume automatically by default.
   - `PYTEST_DEBUG_TEMPROOT`: Pre-set to `${DISKM_SCRATCH}/tmp` so pytest debug artifacts and test scratch stay off the host root filesystem.
   - `BASH_ENV`: Pre-set to `$HOME/.bashrc` across shell configurations and `settings.json` so non-interactive agent bash subshells inherit the Scratch environment automatically before any interactive shell guards.

1. **Repo-Scoped Build, Test & Evidence Directories (Managed Lease + Admission)**
   ```bash
   # Run in a supervising Bash shell on the producing host, inside its checkout.
   repo="$(git rev-parse --show-toplevel)" || exit 1
   root="$(diskm volume path scratch)" || exit 1
   out="$(diskm scratch-new "$repo" trial --kind build --owner-pid "$$")" || exit 1
   # Placement check requested 2026-12-15 by the workflow owner. It grants no permission to use hosts or delete data.
   [ -n "$root" ] && [ -d "$out" ] && [[ "$out" == "$root"/runs/* ]] || exit 1
   # Replace this sample producer with the foreground job that writes to "$out".
   if git rev-parse --verify HEAD > "$out/revision"; then
     diskm scratch-finish "$out" completed || exit 1
   else
     status=$?
     diskm scratch-finish "$out" abandoned || echo "Could not finish lease: $out" >&2
     exit "$status"
   fi
   ```
   - Allocate and verify a separate run on **each host that writes output**, including SSH targets. A local lease covers only its own host. Keep source in its assigned checkout and use the returned directory for disposable output. Use `--kind evidence` for evidence. Keep the supervising shell alive until the producer exits. Any process of the same user on that host may then finish the lease.
   - If Scratch is full, preview eligible cleanup there, reclaim only verified, authorized paths and retry. Alternatively, for portable work, measure an authorized peer and allocate there before moving the work. If no suitable host can allocate, report the failure and stop that step. Never substitute an arbitrary home directory, `/tmp` or a global `TMPDIR` change.
   - Idle build and evidence runs can expire after the content floor. Live or unknown owners, open files, working directories and evidence holds protect them. Publish evidence that must survive cleanup to durable storage.
   - Pass `--owner-pid <PID>` (a process of the same user) to bind the run to a long-lived producer; the run is then kept while that process lives.
   - `scratch-dir` provides no lease. A shared directory may expire as a whole, and one fresh sibling can keep older output around. Give independent runs separate leases.
   - `diskm scratch-new` enforces volume health, admission control, default content-floor recency, and active-lease protection.

2. **Short-lived helper files, PR bodies and logs**
   ```bash
   # Resolve the host's active Scratch root (or create/return a subdirectory inside it)
   SCRATCH_ROOT="$(~/.claude/skills/scratch-space/scripts/scratch-dir.sh)"
   SCRATCH_TMP="$(~/.claude/skills/scratch-space/scripts/scratch-dir.sh tmp)"
   ```
   - Example (`gh` PR/issue body file):
     ```bash
     BODY_FILE="$(~/.claude/skills/scratch-space/scripts/scratch-dir.sh gh)/pr_body_$$.md"
     ```
   - Use this temporary directory only for small helper files. Use the managed run above for frame dumps, disposable clones and independent probes.
     ```bash
     SCRATCH_TMP="$(~/.claude/skills/scratch-space/scripts/scratch-dir.sh tmp)" || {
       echo "Scratch resolver unavailable; refusing allocation" >&2
       exit 75
     }
     [ -n "$SCRATCH_TMP" ] || {
       echo "Scratch resolver returned an empty path; refusing allocation" >&2
       exit 75
     }
     WORK_DIR="$(mktemp -d "$SCRATCH_TMP/work.XXXXXX")" || {
       echo "Scratch allocation failed" >&2
       exit 75
     }
     ```
   - Example (dev/test server logs):
     ```bash
     LOG_DIR="$(~/.claude/skills/scratch-space/scripts/scratch-dir.sh "logs/${REPO_NAME}/${BRANCH_NAME}")"
     ```

## Task-Scoped Teardown

For an aged task-scratch container, preview with `diskm cleanup-task-scratch --dry-run --roots <exact-dedicated-task-parent>`. This scans eligible task-container names beneath the supplied root; use it only when that root is dedicated to this task and the preview identifies only its disposable container. Its safety checks preserve live/open paths, secret-like filenames, and containers with dirty or unpushed nested repositories, but it can remove clean, pushed linked worktrees, so do not use it where those are intentional. The filename check is not a scan for secrets inside ordinary files; inspect the disposable scope rather than treating it as content protection. Add `--clean` only when the preview is correct and removal is authorized.

`diskm scratch-prune` is a pool-wide C14 cleanup command, dry-run by default; it does not accept an arbitrary single-path target. Do not use it to tear down one task directory. If the existing scoped cleanup command cannot safely identify the task container, leave it in place and report that limitation; never substitute `rm -rf` on a variable path.

## What NOT to Put in Scratch

- **Git worktrees on managed hosts**: Use `~/.worktrees/<repo>/<name>` via `diskm worktree-new <repo-path> <branch>`. Never put managed-host git worktrees in Scratch or `/tmp`. A hosted agent working in its own isolated cloud workspace follows the hosted-agent checkout guidance above.
- **Durable reports & roadmaps**: Keep in `~/roadmap/`.
- **Mutable agent state, credentials & transcripts**: Keep in `$HOME` (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.config`).
- **Global `TMPDIR`**: Never remap global `TMPDIR` or replace `/tmp`.

## Host Provisioning Reference

Operators provision or inspect the quota-bounded Scratch volume via `diskm`:
- Provision (optional, recommended 200 GiB): `diskm setup --scratch [--quota-gb 200]`
- Query active mountpoint: `diskm volume path scratch`
- Check volume status: `diskm volume status scratch`

## `/tmp` workspaces are prohibited — enforcement depends on the host

A `PreToolUse` scratch-routing guard, where the host installs one (a hook wired into the
active runtime's settings, exit 2 = blocked), rejects tool calls that would create a
**workspace** under `/tmp`. It fires for `git clone`/`git worktree add`/`mkdir`/`mktemp
-d`/`cp`/`rsync`/`tar -C`/`unzip -d`/`pip --target` destinations and for document
writes under `/tmp`.

Why blocking rather than advice: `/tmp` is on the root filesystem whose free space gates
self-hosted runner admission, and lane clones there have drained a CI fleet twice
(20 -> 0 containers, then 20 -> 7). Relocating existing directories did not stop new ones
appearing, so a host that installs the guard enforces the rule there.

**This export does not ship that hook.** Enabling it is a host decision; where it is not
installed, the rules below are still the required behavior for an agent, and nothing
rejects a violation automatically.

`/tmp` remains correct — and is allowed — for: logs (`.log`), sockets, pid/lock/marker
files, single temp files, `.json`/`.jsonl` state, scripts (`.sh`/`.py`), pip unpack
dirs, X11/ssh-agent/chromium profile dirs. Durable documents belong in the reports
repository, never `/tmp`.

Where the runtime's own temp already points at the scratch volume, the guard covers the
Bash commands an agent types, which is where the drift was. A human operator can bypass
one call with `SCRATCH_GUARD_ALLOW_TMP=1`; an agent never sets it on its own behalf.
Global `TMPDIR` is still never remapped and `/tmp` is never replaced.

Do not "fix" disk pressure by moving workspaces into the scratch volume and calling it
reclaimed: on Linux, the scratch volume is a loop-mounted image inside the same root
filesystem, so relocating data there returns zero host free space (freeing blocks inside
the image requires root `fstrim`/`discard`). Reclamation means deleting, not relocating.
