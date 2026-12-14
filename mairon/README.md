# Mairon

Mairon opens a conversation with Instinct. Activity lets you choose a Mac or Linux
worker, inspect its result and request a stop. The Linux host keeps the
queue. A worker can run the bundled recovery exercise, run the installed
Rust tests or use a one-call grant for read-only analysis or a local patch
proposal.

**Developer preview.** The queue and worker commands are real. Review cards
and example conversations use fixtures. The assistant catalog ranks simulated
placements without dispatching them. Chat uses Mac Messages. The separate iPhone Messages option opens a draft for review. The app does not merge PRs, deploy code or
automatically apply a proposal.

```mermaid
flowchart LR
    App[iPhone] -->|Activity only, private HTTPS| Queue[Linux queue]
    Linux[Linux worker] <-->|local| Queue
    Mac[Mac worker] <-->|SSH| Queue
    App <-->|Chat over private HTTPS| Bridge[Paired Mac]
    Bridge <-->|iMessage with conversation ID| Instinct
    App -->|Optional Messages draft| Instinct
```

See [the system diagram and acceptance criteria](REPAIR-AND-CHAT.md).
Typing a greeting in chat never runs a worker action. Send delivers the message
to the configured Instinct conversation through the paired Mac. The header
requests Instinct-only inference, authenticated Tailscale HTTPS and the applicable
AGENTS.md for authorized work. The app cannot attest which model the peer uses.
Only a reply from the fixed peer with a matching message ID appears in chat.
Pull down to check for late replies. Open in Messages is an explicit fallback.
Replies to that draft stay in Messages. Activity holds work, evidence and stop controls.

## Try it without installing a service

From the repository root, use Rust 1.89 or later. The first build may need
to download dependencies. The following commands create a private temporary
queue and list one job. They do not contact an assistant or start a worker.

```sh
state=$(mktemp -d)
printf '%s\n' '{"op":"submit","id":"demo-1","host":"linux","kind":"recovery","payload":"Run the recovery exercise"}' |
  cargo run --quiet --locked --manifest-path mairon/runtime/Cargo.toml -- queue "$state"
printf '%s\n' '{"op":"list"}' |
  cargo run --quiet --locked --manifest-path mairon/runtime/Cargo.toml -- queue "$state"
```

Look for `demo-1` with status `queued`. Run the Swift tests on a Mac with
`swift test --package-path mairon`. See the [design and scope](DESIGN-HANDOFF.md)
and [registry specification](registry/SPEC.md).

## Run the Rust workers

From the `mairon/` directory use Rust 1.89+ and Cargo. Run `cargo test --locked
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

### Pair chat from the Mac

Use the Mac account that already has the one-to-one Instinct iMessage thread.
The account needs Messages access in the launching terminal, an existing
`~/.config/instinct/config.json` with one `imsg_contact`, and `imsg` on PATH.
The following first-run commands create private state and start the bridge
in that terminal. Keep the Mac awake and the process running. After restart,
run the last command again with the same state. Never reuse the queue credential.

```sh
state="$HOME/.local/share/mairon/chat"
umask 077
mkdir -p "$state"
if test ! -e "$state/bearer"; then openssl rand -hex 32 > "$state/bearer"; fi
if test ! -e "$state/peer"; then jq -er .imsg_contact "$HOME/.config/instinct/config.json" > "$state/peer"; fi
python3 scripts/mairon_chat.py --state "$state"
```

In a second terminal, use a dedicated private Serve port. Check that 10000
is unused before first setup. Keep Funnel disabled for this port. Install the
signed development app, unlock the paired phone and run the installer.

```sh
tailscale serve --bg --https=10000 http://127.0.0.1:18796
python3 scripts/mairon_pair_chat.py --device "$device"
```

A successful receipt verifies the phone can reach the Mac and read the
configured thread metadata. It sends no test message. The chat token permits
sending to that one peer. Protect the Mac ledger and phone history, which
contain message text. The installed imsg client passes outgoing text in process
arguments. To revoke access, stop the bridge, rotate the token, and pair again.

### Pair Activity from the Mac

Install the signed app on an already paired development iPhone. Unlock the
phone and connect it to the private network. From the repository root on
the paired Mac, use the phone identifier from `xcrun devicectl list devices`,
the Linux SSH alias and the local Instinct JSON file with one `imsg_contact`.

```sh
python3 scripts/mairon_pair.py --device "$device" --host "$queue_host" \
    --contact-file "$contact_file"
```

The helper verifies the authenticated list on the queue host's own
Tailscale Serve origin and transfers the contact, origin and bearer into
the app's private cache via developer pairing. This grants access to the
single-user queue. Only provision a trusted phone. The phone consumes and
removes the transfer on launch, rejects data past its five-minute expiry,
and stores the credential in origin-specific Keychain storage. A matching
receipt reports the live job count. An offline result means the connection
has not been verified. Reconnect Tailscale and refresh Supervisor. Settings
remains available for manual recovery. Pairing sends no messages and makes
no new task requests. Use one trusted Mac for setup. The installer serializes
attempts for that Mac account and releases its lock when it exits. If a
transfer is interrupted, retry from the same Mac. If cleanup fails, expiry
prevents import but the underlying bearer remains valid. Rotate it if the
phone is no longer trusted. The app uses standard HTTPS certificate checks,
blocks redirects and sends the bearer only in the Authorization header.
The Keychain entry is device-local and unavailable while locked.

## Local authority and recovery

Only the trusted queue CLI can grant agent work or transfer it. An agent job
waits until the queue owner sends an operation with op grant, the submitted
id, host, generation (initially zero), exact payload, calls set to 1, and
expires set to the last permissible dispatch boundary in Unix seconds.
The queue consumes one invocation when it records the transition to running.
This counts CLI launches. Provider cost and token usage need independent
metering. A new grant cannot replace a consumed grant.

For a queued job with no prior evidence, send op handoff with id, host,
generation and target. Transfer increments generation and clears the old
grant. Claimed or started work cannot be transferred. Stop requests take
precedence over startup recovery.

At startup the owning worker publishes any saved terminal report first.
An interrupted recovery exercise can resume at a verified stage boundary.
The worker waits up to two seconds for the previous checkpoint lock. A
missing proof, unresolved intent or still-busy runner leaves the job in
reconciliation. Inspect the job directory and queue evidence before issuing
any replacement. Locks release on process exit. Use the installed worker
manager to inspect the existing owner before restarting.

Run the local regression suite from runtime with
`cargo test --locked --offline`. The worker_loss test starts isolated workers
and exercises two restarts, malformed checkpoints and pending report delivery.

For a zero-provider-spend proposal, a trusted local grant can include
`local_patch` with the exact `source` excerpt, numeric loopback `port` and
an installed local Ollama `model`. Use a cloud-disabled local server. The
worker checks local model metadata, sends the authorized excerpt and goal
to loopback, and saves the proposed replacement in the job directory.
Completion means the proposal is available for review. Inspect the edit,
apply it in an isolated checkout, and run the same failing test before
accepting a fix. The worker never executes generated code.

### Verify a reviewed Python proposal

The app shows a finished local proposal as **Proposal · unverified**. A trusted
coordinator can attach a decision to that same job with the local queue CLI.
The HTTPS gateway only reads this decision. The original worker report stays
intact, and a conflicting second decision is refused.

For a Python project using unittest, run the repository's
`scripts/mairon_verify_python.py` on the queue host from the target Git
repository, with Python 3.12+ and Git. Review the pinned revision, the entire
test file including the new regression, and the exact replacement first.
Supply the SHA-256 of the bytes you approved. Run in a disposable environment
with no unrelated credentials. The temporary Git snapshot protects the
working tree from edits but provides no security sandbox for executing code.

```sh
python3 "$verifier" --mairon "$binary" --state "$queue" --id "$job" \
  --revision "$full_commit" --target "$source_path" \
  --test-file "$test_path" --regression "$reviewed_test_file" --case "$test_name" \
  --candidate "$replacement_file" --approved-sha256 "$approved_digest"
```

Both paths identify existing files relative to the pinned repository root.
Each test subprocess has a 180-second deadline. A timeout aborts verification
without recording a receipt; rerun with a test setup that completes within the
deadline.
The granted excerpt must occur exactly once. The coordinator overlays the
reviewed test file and requires one failing test matching the case selector.
It compiles the exact substitution, reruns that test and compares the
test file on both revisions. Use ordinary unittest methods defined in the
reviewed module and give each subtest unique, stable parameters. An ambiguous
case or a different set of tests leaves the proposal unverified. Only a clean pass earns **Verified repair**. A compilation failure
or failing test gives **Rejected proposal**. Setup errors leave the proposal
unverified. Refresh work to see the decision and summary.

The local `verify` operation trusts the coordinator for test execution and
revision provenance. It checks the job, final evidence digest, granted source
and candidate hashes, and stores the revision and test file digest. It cannot
apply the edit or merge a change.

## Instinct status receipts

On a job card, choose Ask Instinct about this job and review the composed
message in Messages. A reply begins with `MAIRON work-id | status text`.
The coordinator can import a verified reply from the configured peer by
sending one JSON request to the local queue CLI on the queue host, with
op `instinct-note` and line set to that first line. Check the sender and
work ID before importing. Refresh the app to see the latest note.

Both free-form and job-specific Messages drafts start with the action and
verification guidance from the skills repository. The original request follows
on its own, with any work ID intact. Each draft includes a link to the Dot
handbook and ask Instinct to check Tailscale from its current worker. Report
the time, origin, peer and ping result, then the separate HTTPS result.
A gateway success does not establish direct peer access. If the ping fails,
follow the handbook recovery steps and retry once. Keep credentials and
approval links out of replies. The app asks for proof and does not validate
a peer's network status itself.

This is a coordinator-assisted handoff. The public API cannot write notes.
The note preserves the worker status, timestamp and evidence, and replaying
the same line has no effect. It carries no authority to dispatch work.

## Set up your assistant and tool selection

Run `./mairon/install.sh` from the project root with Bash, Git and Rust
1.89+ (Cargo). Supply a local checkout of your own Git repository with a
committed `mairon/catalog.json` following [the example](registry/catalog.example.json).
The script builds the CLI and asks which assistants and tools you want.
Leave either answer blank to browse first. Review the discovered IDs, keep
your picks with Enter, replace them with a list, or type `*` for all current
entries. Confirm the displayed selection to save or replace it.

Run `./mairon/install.sh --check` to reopen the saved selection, or append
a scenario file to preview placement. The registration lives under
`${XDG_CONFIG_HOME:-$HOME/.config}/mairon/registration.json`. It references
the local checkout and exact Git commit. Run setup again to adopt changes.
Only selected assistants, their machines and the selected tools appear in
this preview. Setup verifies catalog bindings offline. It does not install
a service, connect accounts, verify live capabilities or authorize jobs.

## Preview assistant placement

The offline registry answers which assistant and machine would qualify for a
step under a simulated set of conditions. It never contacts an assistant,
runs a plugin, installs software or grants permission. The supplied receipts,
costs, clock and verification flags are test inputs. Do not trust this output
as proof of identity or as authorization for live work.

Use a local checkout of your own trusted Git repository. Commit a regular file
at `mairon/catalog.json` following [the example](registry/catalog.example.json).
Use opaque references for accounts and routes. Never put credentials in this
file. Give each assistant account its own ID and list its eligible machines
and tools. A tool such as `custom.story` can expose independent operations
such as `inspect` and `verify`. An adapter ID is a label in this preview.

Read the [offline specification](registry/SPEC.md). From the project root with Git, Cargo and jq installed, enter
the path of the catalog checkout when prompted. To reproduce the example, commit the example
catalog unchanged in that checkout first.

```sh
(
set -eu
mairon_cli() { cargo run --quiet --locked --manifest-path mairon/runtime/Cargo.toml -- "$@"; }
printf "Catalog checkout path? "
IFS= read -r catalog
test -n "$catalog" || exit 1
pin=$(git -C "$catalog" rev-parse HEAD)
mairon_cli registry "$catalog" "$pin"
scenario=$(mktemp)
jq --arg pin "$pin" '.capability_receipts[].catalog_sha=$pin' \
  mairon/registry/preview.example.json > "$scenario"
result=$(mairon_cli registry "$catalog" "$pin" "$scenario")
printf "%s\n" "$result" | jq .placement
)
```

The [scenario](registry/preview.example.json) uses integers for timestamps
in seconds and costs in millionths of one shared currency. Include setup and
downstream costs in the estimates. A missing price cannot qualify a route as
free. No budget permits only zero-cost choices. Each distinct operation must
have current proof on the same assistant, account, machine, route, tool
version, resource and catalog pin. A newer verified denial supersedes a pass.
For review requests, set `requester.distinct_from` to the writer's assistant
ID to exclude that account and require an independent receipt.

Inspect `selected`, `excluded` and `dispatch`. With the example data, Muse on
cmux wins because the preferred assistant has a hosting charge. Change that
charge to zero and Instinct wins. Advance the scenario clock to 121 and
neither receipt qualifies. The example makes no claims about real accounts.
