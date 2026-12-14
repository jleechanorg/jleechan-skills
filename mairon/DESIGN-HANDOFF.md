# Mairon developer preview

## Outcome

A single operator can submit a bounded task to one host, follow the same
work ID from a Swift client and inspect evidence after a worker restart.
The Linux queue is authoritative. A Mac worker reaches it over SSH.
The [README](README.md) describes setup and the [registry specification](registry/SPEC.md)
describes offline placement.

## User stories

- [Submit and reconnect](stories/MAI-001.md). Retry an uncertain submission with
  its original ID, endpoint and payload. Keep an unrelated message draft separate.
- [Recovery](stories/MAI-002.md). Resume a packaged exercise at a verified
  boundary. Preserve an uncertain outcome for inspection.
- [Review](stories/MAI-003.md). Inspect a result, request a stop and review
  revision-bound local history. Local decisions have no merge authority.

## Acceptance

Only authenticated requests can list, submit and request stops through the
loopback gateway. The client takes an HTTPS origin without a path. Reusing
an ID for a different request fails. The trusted local CLI owns grants,
handoffs and coordinator-imported notes. Transfers clear outstanding grants.
A worker must own the current generation to report completion. A stale or
uncertain operation cannot authorize an automatic repeat.

## Non-goals

The preview does not replace GitHub, sign in to an assistant, dispatch from
the registry, verify model billing, apply arbitrary edits or merge or deploy
work. Messages requires a person to send the draft. Authenticated two-way
Instinct synchronization, live PR cards, remote approval and push delivery
remain future work.

## Proof plan

Run the Rust and Swift tests and the iOS simulator suite. Exercise an
isolated queue through its actual HTTP handler, including wrong credentials,
retry, worker completion and denied local-only operations. Verify the status
and evidence after a restart. Exercise a local Git catalog with synthetic
prices and timestamps. Verify the app opens on a simulator and inspect
the connection and work controls.

## Fixture boundary

The Swift conversation and review examples use local fixtures. They test
interaction and persistence without a connected service. Only a live phone
and gateway exchange can establish physical-device delivery. A synthetic
receipt cannot establish live access or actual cost.

## Risks

A queue bearer provides broad single-user access. Keep the gateway private,
and keep credentials and local state out of Git. Review the existing owner
and job output before retrying uncertain work. A worker crash, a disconnected
phone and a lost response require different recovery checks.
