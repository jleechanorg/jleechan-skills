# Linux mirror output lifetime

## Outcome

A new Linux mirror owns one build run until its foreground CLI exits. The branch checkout and bootstrap lock remain independent of the output run.

## User story

As an operator running concurrent mirrors, I can resume a live session and find its output without another branch writing into it or a sweep discarding it mid-job.

## Acceptance and terminal example

Given a private registered Scratch fixture mounted at /scratch with a verified checkout at /scratch/mirrors/1/2/repo, the pane supervisor (example PID 3210) runs this command with empty stdin.

    diskm scratch-new /scratch/mirrors/1/2/repo mirror-output --kind build --owner-pid 3210

Example stdout is one path, followed by a newline. Successful allocation exits zero with empty stderr.

    /scratch/runs/20261219/repo/mirror-output-3210-1797720000000000000

Before launch no session option or run exists. The resulting build lease records that path and the live pane owner. Its finish is null. The session publishes that path under @mirror-output-root. OUTPUT_ROOT, CLAUDE_CODE_TMPDIR and PYTEST_DEBUG_TEMPROOT match it through nested Bash. TMPDIR is inherited unchanged. Resume returns the existing directory without allocating another lease or replaying the handoff. Independent branches and a replacement session receive different runs.

A zero exit invokes the following command, leaving a completed finish record. A nonzero exit, including 42, uses abandoned instead. The supervisor suppresses the finish command’s receipt path on stdout and preserves the original CLI exit status.

    diskm scratch-finish /scratch/runs/20261219/repo/mirror-output-3210-1797720000000000000 completed

A failed or wrong-mount allocation must never launch the child. A dead session cannot prove a live lease.

## Non-goals

No change to caller model, effort, credentials, source synchronization, cleanup thresholds, or other mirror hosts. No destructive action against real runs.

## Proof plan and mock exemption

Run tests/test_mirror_settings.py with the real diskm, tmux and a disposable ext4 FUSE mount. Check the lease before and after both exit paths, preserve a concurrent live lease and dirty checkout during scoped fixture expiry, and reject misplaced output. Check installation separately with tests/test_installer.py. This is a terminal and filesystem contract with no rendered UI.

## Risk

An abrupt supervisor kill can prevent the exit trap from writing a finish record. Preserve ordinary owner checks and inspect the lease before attributing or reclaiming any such run.
