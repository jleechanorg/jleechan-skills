# Mairon

Mairon opens on **Queue**. See work in progress, decisions and queued requests.
Use Catch up to see changes since your last review. Run a task explicitly
to ask a worker for a check, recovery exercise or bounded agent proposal.

**Chat** contains a Lanes picker. Each recipient has its own draft and
conversation. A message stays with its selected destination. Send another
while waiting, cancel an offline message before dispatch, or check an
uncertain delivery without resending it. Instinct uses Mac Messages.
The separate Open in Messages option creates an iPhone draft for review.
Replies to that draft stay in Messages.

**Cards** lists work and open pull requests with links, commit-specific
evidence, repository workflow and recorded decisions. **History** contains
past work and decisions. Decisions are records on the paired Mac. They
do not post a GitHub review, merge or deploy. A changed head needs a
new decision. Example scenarios and registry rankings are still fixtures.

```mermaid
flowchart LR
    App[iPhone] <-->|Work| Queue[Linux queue]
    Linux[Linux worker] <-->|local| Queue
    Mac[Mac worker] <-->|SSH| Queue
    App <-->|Private HTTPS| Bridge[Paired Mac]
    Bridge <-->|iMessage| Instinct
    Bridge <-->|Authenticated HTTPS per destination| Hosts[Orchestrators and workspaces]
    Bridge <-->|Account-bound browser session| Dot
    Bridge -->|Read PRs and checks| GitHub
    Bridge -->|Local decisions by revision| History
```

## Configure direct destinations and reviews

Keep configuration in the private chat state directory on the Mac. Keep
stable IDs assigned to the same recipient. Do not reuse an ID when
replacing a destination. An endpoint must implement the authenticated
`/v1/chat` protocol with `ping`, `send` and `status`. Use a different
owner-only bearer file per endpoint. Each HTTPS origin is private and
uses a certificate valid for its hostname. Example `destinations.json`:

```json
{
  "build-host": {"name":"Build workspace","kind":"https","endpoint":"https://build.example.invalid:10002","credential":"build.bearer"},
  "review-dot": {"name":"Review Dot","kind":"dot","account":"review"}
}
```

For a Codex-backed orchestrator, run the following on its host. Expose
only the loopback service on a private HTTPS origin. The lane name matches
its destination key. The configured Codex account runs in the given
checkout with its existing permissions. Use a dedicated workspace.

```sh
python3 scripts/mairon_orchestrator.py --state "$bearer_file" \
  --lane build-host --repo "$checkout" --port 18798
```

After a failed attempt, check the account and service before restarting
with `--clear-unavailable`. This checks login, which cannot confirm
remaining usage. An interrupted send is uncertain. Dot requires a matching
account and an available composer. A flattened browser read lacks sender
identity, so it cannot establish a verified Dot reply.

Two conditions show a destination as Offline. An orchestrator that reports a
usage limit stays unavailable after the limit lifts until it is restarted with
`--clear-unavailable`. A Dot destination needs an installed `dot.sh` that
provides `read-structured <nonce>`; an older copy leaves it Offline. After
changing `scripts/mairon_chat.py`, reinstall the relay so the running copy
matches the repository.

Configure each repository in `repositories.json` on the paired Mac.
For example, `{"owner/repo":{"workflow":"Review checks and evidence","decisions":true}}`
sets the displayed workflow and permits local decisions for that repository.
The Mac reads up to 100 open pull requests per configured repository using
the signed-in GitHub CLI. A decision rechecks the open PR and full head.
This configuration does not alter repository merge policies.

Queue decision tasks come only from the private `decision-requests.json` file
beside the chat `bearer` file. Add an explicit request with the repository, PR
number, full current head SHA, human owner, and unresolved state. For example:

```json
[
  {
    "repository": "owner/repo",
    "number": 42,
    "head": "0123456789abcdef0123456789abcdef01234567",
    "ownerType": "human",
    "owner": "alice",
    "state": "unresolved"
  }
]
```

GitHub reviewer requests, drafts, routine review activity, and the repository
`decisions` setting alone do not create a Queue task. The record is matched to
the live open PR's exact head. A stale head is not counted. Recording a local
decision marks the matching request resolved. Keep this file private with the
other chat state.

To show private media on a card, use `review-media.json`, keyed by
`owner/repo#number@fullsha`. Each value is an array of objects containing
`lane`, `turnID` and `attachments`. Each attachment has the opaque `id`,
`kind` (image or video) and `label` (before, after or null) from the
matching reply. The bridge checks thread membership before returning
bytes. The app displays before and after together and provides a retry
on failure. Links in untrusted PR text cannot supply private media paths.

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

## Check the chat orchestrator headlessly

`scripts/mairon_orchestrator.py` is the loopback `/v1/chat` listener each
host already runs (one per host and lane). `scripts/mairon_headless.py`
checks it without the app. It has three commands only.

```sh
python3 scripts/mairon_headless.py fixture-smoke --lane mac   # or --lane linux
python3 scripts/mairon_headless.py health --lane mac \
  --origin https://<machine>.<tailnet>.ts.net --bearer-file <owner-only file>
python3 scripts/mairon_headless.py fallback-smoke   # see Linux fallback below
```

`fixture-smoke` needs no credentials or network. It makes a private
temporary directory with a disposable checkout, ledger and generated
bearer. It starts its own orchestrator child on an OS-picked `127.0.0.1`
port. The child serves the real handler with a deterministic stub engine
and refuses any non-loopback connection. The driver runs `health`, `ping`,
a `send`, a bounded poll to the fixed reply, the same send again, a
changed body (400) and an unknown id (404). It then restarts the child on
the same ledger and reads the turn back. It stops each child, waits for
it and deletes the directory, including on failure. It does not touch a
running service or its state.

`health` sends one authenticated `{"op":"health","lane":...}` and nothing
else. The origin must be `https` to a Tailscale `*.ts.net` name, or
`http://127.0.0.1:<port>` for a receipt taken on the host itself. A path,
query or user info is refused before any connection. TLS verification
stays on, proxies are not used, redirects are not followed and a refusal
is never retried. The bearer file must be owner-only.

Each command prints one JSON receipt and never prints the bearer. Exit 0
means `result` is `ok`. `fixture-smoke` reports the checkout's `HEAD`
revision (uncommitted changes are not reflected), lane, each step's
status, the correlation id and `stub_turn_calls`, which must be 1.
`health` reports `ok`, `wrong_destination` (409 or another lane),
`unauthorized`, `not_ready` (503), `redirect_refused`, `tls_refused`,
`offline` or `uncertain`. The server returns `lane`, `protocol`, `mode` (`service` or
`fixture`) and `revision`. The revision comes from `--install-manifest`
(a JSON file with a full `revision`) and is otherwise `unknown`.

A `health` 200 means the process can serve that request. It does not mean
the engine is logged in, ready or under quota. `health` runs no engine
command, clears no latch and replays nothing. `ping` checks the engine
login and can clear an expired latch and resume queued work, so it is not
a side-effect-free liveness probe.

The daemon is the single owner of its ledger. It takes an owner-only lock
(`.<bearer>.orchestrator/owner.lock`) before reading state, and binds its
port and listens on it before it loads the ledger, clears a latch or replays work. A second
daemon on the same ledger, or one whose port is busy, exits non-zero and
leaves the ledger unchanged. `--clear-unavailable` takes the same lock and
fails while the service is running. Stop the service with its manager
first.

### Linux fallback for new work

`scripts/mairon_fallback.py` is the caller-side policy for sending new
work to Linux when the Mac route is unreachable. It is built on the
local-backend implementation head
`cbc396b8adf46a5061c99c364b9ca6c690b10abe` (authenticated `health`,
per-ledger lock, pre-worker bind and the fixture driver above). It is
failover of new work, not high availability: nothing in flight moves.

```sh
python3 scripts/mairon_headless.py fallback-smoke
```

- **Eligible work.** Only work explicitly marked portable (`either`) can
  use Linux, and only if Linux declares every required capability and,
  for work pinned to a revision, reports that exact revision. Explicit
  Mac work, and work whose scope is unknown, stays on Mac. An explicit
  Linux request does not depend on Mac health.
- **When it switches.** Two Mac availability failures (timeout, DNS,
  connect, 502/503/504) at most 10 seconds apart, the latest at most 30
  seconds old, plus a Linux `health` result no older than 30 seconds. One
  failure leaves Mac degraded and nothing is sent. Probes use a 3-second
  timeout, no proxy and no redirects. `health` proves the process and
  route, not engine login or quota.
- **Scope errors fail closed.** A 401/403, TLS failure, redirect, wrong
  lane, mode or origin, unsupported protocol, malformed health, an
  unapproved or unconfigured Mac route, or Mac and Linux sharing an origin
  or credential reference: nothing is chosen, even if Linux is healthy.
- **Route reason.** Every decision names the actual lane and why:
  `mac_preferred`, `linux_fallback:mac_unreachable`,
  `linux_fallback:mac_recovering`, `mac_recovered`, `explicit_mac`,
  `explicit_linux`, `bound_to_first_lane`, or, when nothing is sent, the
  blocking status such as `mac_degraded` or `mac_rejected:auth_401`.
- **One lane per request.** Before the first send the caller atomically
  records the request UUID, lane, origin and a dispatch-started marker in
  its own owner-only store. Routing records hold no message body, reply
  or bearer. There is no shared ledger between hosts.
- **Uncertainty.** A lost reply, a crash after the claim, a busy answer or
  a later `404` leaves the request `uncertain` on its first lane. It is
  never re-sent and never moves to the other host, including after a
  restart. Resolve it on the original lane: read `status` there with the
  same UUID once that lane is reachable. If that lane says `404`, the
  owner decides whether to start new work with a new UUID.
- **Failback.** While in fallback, portable work goes back to Mac only
  after an unbroken run of Mac health successes whose first and latest
  are at least 15 seconds apart, the latest at most 30 seconds old. Any
  failure resets the run. The fallback flag survives a caller restart.
  Work already on Linux keeps being read on Linux. Nothing is replayed,
  and there is no extra poller.

Today only loopback fixture origins are sent to. For a live route the
choice is advisory: nothing is claimed or sent. `fallback-smoke` starts a
Mac and a Linux fixture child with disjoint generated bearers, ledgers and
OS-picked `127.0.0.1` ports. It runs healthy Mac dispatch, a wrong-credential
Mac probe that blocks fallback, a dropped Mac reply, two-failure fallback,
held Mac-only work, a caller restart, a Mac restart on the same ledger and
port, and failback. Its policy clock is simulated; every request is real
loopback HTTP. The receipt lists probes with their elapsed time, each
decision and reason, reconciles, restarts, stub turn and send counts, and
`cross_route_sends`, which must be 0. It prints no bearer or message text.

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
JSON submit, list or stop and Authorization Bearer. The paired installer supplies the origin
and credential. Keychain entries are scoped to that origin.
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
sending to configured destinations and reading the authorized workspace. Protect the Mac ledger and phone history, which
contain message text. The installed imsg client passes outgoing text in process
arguments. To revoke access, stop the bridge, rotate the token, and pair again.

### Pair work from the Mac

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

Both draft types include the correlation ID. A free-form draft contains the
user's original message; a job-status draft contains a generated question
scoped to the job ID, not the original task request.
The header is minimal: the `MAIRON <id>` line, links to the Dot `AGENTS.md`
`#act-dont-ask` section, the Dot handbook and [SOUL.md](SOUL.md), and the
reply-format line. It carries no diagnostics, so a greeting is just a greeting;
the behaviour it asks for (act on the outcome, report unreachable destinations
instead of rerouting, explicit requests first) lives in SOUL.md.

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

### Offline Linux Slack fallback fixture

Run `python3 -m unittest discover -s tests -p test_mairon_transport_fallback.py -v`
from the repository root. This suite models Mac Messages availability independently
of host health, verifies one synthetic Slack bot/channel, and tests durable one-time
claims using a temporary directory and stub transports. It never opens Slack,
Messages, a live credential store, or a host connection. Advisory route loss cannot
send, and an uncertain claim remains pinned across restart. This is not a real
fallback route or proof that a Slack identity, channel or live relay is enabled.
