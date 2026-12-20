# codexa

- Create Git worktrees only via `diskm worktree-new` under `~/.worktrees/<repo>/<name>`. Verify the location.
- Launch each disposable build, test, render, worker or retry through one `diskm run` invocation. For example: `purpose=roster-render; bytes=2000000000; diskm run --repo "$PWD" --purpose "$purpose" --kind build --budget-bytes "$bytes" -- ./render.sh "$@"`. The wrapper allocates the single leased `OUTPUT_ROOT`; use `--kind build` for regenerable work and `--kind evidence` when the primary payload needs evidence-run retention. The byte budget is charged once per logical job and shared by all child workers and retries. Pass `OUTPUT_ROOT` to every output-producing tool. Never allocate a second `scratch-new` run for a command already launched by `diskm run`.
- Until the installed CLI supports `diskm run`, use this migration pattern for regenerable work:

  ```sh
  set -eu
  test "$#" -ge 3 || exit 2
  purpose=$1
  bytes=$2
  shift 2
  case "$bytes" in ''|*[!0-9]*) exit 2 ;; esac
  test "$#" -gt 0 || exit 2
  OUTPUT_ROOT=$(diskm scratch-new "$PWD" "$purpose" --kind build) || exit 75
  export OUTPUT_ROOT
  scratch_root=$(diskm scratch-dir) || exit 75
  case "$OUTPUT_ROOT" in "$scratch_root"/runs/*) ;; *) printf '%s\n' 'unregistered Scratch path' >&2; exit 75 ;; esac
  test "$(realpath "$OUTPUT_ROOT")" = "$OUTPUT_ROOT" || exit 75
  diskm scratch-lease "$OUTPUT_ROOT" | python3 -c 'import json,sys; x=json.load(sys.stdin); assert x["lease"]["filepath"] == __import__("os").environ["OUTPUT_ROOT"] and x["owner_process_state"] == "live"' || exit 75
  mount=$(df -P "$OUTPUT_ROOT" | tail -1 | awk '{print $1, $6}')
  root_mount=$(df -P "$scratch_root" | tail -1 | awk '{print $1, $6}')
  test "$mount" = "$root_mount" || exit 75
  available_kib=$(df -Pk "$scratch_root" | awk 'NR==2 {print $4}')
  test "$available_kib" -ge "$(( (bytes + 1023) / 1024 ))" || exit 75
  finish=abandoned
  trap 'wait; diskm scratch-finish "$OUTPUT_ROOT" "$finish"' EXIT
  ./render.sh "$@"
  finish=completed
  ```

  This allocates one lease and checks the real registered mount and live lease owner before starting the child. Do not allocate a second lease for its output. If `scratch-new` returns `/tmp`, an unregistered or mismatched mount, no live producer lease, or insufficient space, stop and report the refusal. Do not fall back to a direct launch. After `diskm run` is available, never bypass its denial or retry through this migration path.
- Stream video directly to FFmpeg and avoid local frame sequences. Count temporary evidence for the whole logical run across workers, logs, retries and intermediates, including many small files. At 10 MB aggregate, send authorized sanitized temporary evidence to `gs://wa-test-evidence/agent-evidence-7d/<repo>/<unique-run>/` after verifying the age-7 Delete rule. Verify each object's size, checksum and generation, and persist a small receipt with the `gs://` URI, generation, size and checksum before finishing its lease. Keep private or longer-lived evidence on its authorized durable route. Release verified disposable intermediates only through Disk Magician and subject to its holds and retention rules. For a small standalone temporary file, use `diskm scratch-temp-file "$PWD" "$purpose"`. Never put workspaces in `/tmp` or remap `TMPDIR`.
- Keep durable reports in `~/roadmap/` and agent state in your home directory. Preserve unrelated work and confirm the exact target and authorization before destructive cleanup.
- Only on request or when the task needs it, read the relevant `SKILL.md` under `~/.claude/skills/` or the repo’s `.claude/skills/`, `.codex/skills/` or `.agents/skills/`, or consult the applicable repo `AGENTS.md`. Never preload these files or their catalogs.
