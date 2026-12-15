# Offline Mairon transport fallback fixture

## Outcome
Prove that fresh, explicitly eligible synthetic work can select the Linux Slack fixture when the Mac Messages fixture is unavailable.

## Non-goals
No production transport, new host route, secret read, Slack installation, external network, live send, or ledger migration.

## Acceptance
Only an exact synthetic bot/channel binding is accepted. Host-only failure, unknown or stale status, and identity failures do not authorize a send. A durable claim precedes the stub; no duplicate invocation or reroute occurs after timeout, crash or recovery.

## User story
An operator can prove fallback policy offline before choosing whether to authorize any real transport.

## Proof plan
Run the focused Python tests and existing Mairon regression suite. Verify persisted claim inside the stub and deny socket/DNS networking during each fixture.

## Mock
Synthetic Mac Messages unavailable, synthetic Linux Slack binding verified, one fixture claim written. The stub may drop its acknowledgment; the original route stays pinned.

## Risk
Browser or host reachability does not prove delivery permission. The fixture does not model or enable a real Slack account or real recipients.
