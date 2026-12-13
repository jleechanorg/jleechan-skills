# Mairon

The Swift app offers supervisor jobs and a separate Messages handoff to Instinct.
Review cards and local chat examples are fixtures. Messages requires the user
to send the draft. Instinct needs its own authenticated route to submit work.

## Run the Rust workers

From this directory use Rust 1.89+ and Cargo. Run `cargo test --locked
--manifest-path runtime/Cargo.toml` and `cargo build --release --locked
--manifest-path runtime/Cargo.toml`. For a detached restart exercise, run
`deploy/run-acceptance.sh "$output"` with a private, existing output directory
on Linux with a systemd user manager. Inspect the printed unit with journalctl
and the three receipts in supervisor-state.json. This packaged workload
intentionally fails once, restarts, diagnoses a randomized mismatch and checks
the correction.

Run `deploy/install-worker.sh` on Linux, then `deploy/install-worker.sh HOST`
on macOS with the Linux SSH alias. The Mac needs noninteractive SSH access.
The installer expects a first installation and leaves existing services alone.
Linux owns the queue under ~/.local/state/mairon. Each worker runs from
~/.local/share/mairon and claims only its host's jobs. Inspect mairon.service
in the systemd user manager or org.mairon.worker in launchd. On Linux, run

    echo '{"op":"list"}' | ~/.local/share/mairon/bin/mairon queue ~/.local/state/mairon

Submit with op submit plus a unique id, host (linux or mac), kind and payload.
Reuse the same id and body for retries. Stop takes op stop and id. Jobs are
check (offline Rust tests), recovery (the bundled exercise), or agent (read-only
Codex analysis of the installed runtime, requiring a signed-in CLI). A stop
request is asynchronous. Reconcile means the worker lost certainty about
an active job. Inspect the recorded output before deciding whether to retry.

## iOS

Run `swift test` on Mac. Open Mairon.xcodeproj and choose an iOS destination.
The bundled gateway user service expects a separately provisioned private
bearer file at ~/.config/mairon/bearer. Expose its loopback port 18794 only
through an authenticated private HTTPS route. The API is POST /v1/work with
JSON submit, list or stop and Authorization Bearer. Enter the HTTPS origin
and credential in the app. Keychain entries are scoped to that origin.
The bearer authorizes the whole single-user queue. No merge or deployment
operation is exposed.
