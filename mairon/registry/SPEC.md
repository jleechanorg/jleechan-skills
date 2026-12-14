# Offline assistant placement

## Interactive registration

**Outcome.** Save the operator's choice of assistants and tools from a
trusted local Git catalog for repeatable placement previews.

**Story.** I can name what I want up front, discover additional options,
then keep, revise or expand my choices before I save them.

**Acceptance.** Ask for both lists before discovery. Show all current IDs,
bindings and operations, then show the effective selection. Save only on an
explicit yes. Cancellation or interrupted input preserves the old file.
Reopen the same commit and project only the chosen assistants, tools and
referenced machines, even when the checkout advances.

**Non-goals and risk.** Account access, tool execution and service enrollment
remain outside setup. Local registration can outlive the checkout. If the
commit disappears, restore the checkout or run setup again.

**Proof and mock scope.** Exercise the real CLI with piped answers, a Git
fixture and isolated settings. Check both the saved file and a subsequent
preview. This terminal flow has no graphical interface to mock.

## Outcome

An operator can register assistants and tools in a Git repository they control
and preview which account and machine could perform a step at a known cost.
The CLI reads the chosen commit even if local files have changed.

## Non-goals

Placement previews never contact assistants, repair a host or approve
spending. Dispatch only queues a job; it never grants the agent call, which
stays with the local queue owner. Live signatures, account enrollment, the complete handbook
inventory and iOS controls are separate work.

## User stories

- As an operator, I can list a custom tool and its operations at a pinned
  revision and see why a particular assistant was excluded.
- As a coordinator, I can compare eligible placements at zero incremental
  cost before considering paid work, and exclude the writer from review.

## Acceptance

One binding must cover all requested operations at the given revision, route,
account, resource and tool version. Reject malformed inputs, duplicate prices
and abbreviated commits. Exclude missing, expired, unavailable or conflicting
proof. A newer verified denial takes precedence. A priced route requires a
sufficient explicit scenario budget. Capability and price eligibility are
settled before route-ranking receipts are considered. Return no selection when
none qualifies. A preview always returns dispatch disabled; only the dispatch command enqueues.

Legacy scenarios may omit `route_receipts`; they retain the existing stable
cost, preference, and machine-class order. When a scenario supplies any route
ranking receipt, the preview uses measured ranking only. Each remaining
candidate needs an exact receipt bound to the pinned catalog, assistant,
account, machine, route, resource, and complete required operation set. The
receipt must verify authenticity, identity, authorization, and availability,
and its observation must be no older than five minutes or beyond its
`expires_at`. A missing, stale, ambiguous, or unverified route receipt cannot
fall back to the legacy ordering.

`task_fit_bps` and `reliability_bps` are integer scores from 0 through 10,000.
`available_capacity` counts available concurrent work slots. The requested
`required_capacity` defaults to one. A route with a failed availability check
or fewer slots than required is excluded. Among eligible routes, selection is
stable: lowest verified cost first, then task fit descending, available
capacity descending, reliability descending, the explicitly named incumbent
route, and stable assistant/machine IDs. The incumbent value is only a
tie-breaker and cannot make an ineligible, saturated, stale, or over-budget
route selectable. This is a read-only preview and does not reserve capacity.
## Dispatch

`mairon dispatch REPOSITORY FULL_SHA SCENARIO QUEUE_DIR` places the scenario
exactly as a preview does, then submits one `agent` job to the worker queue on
the scenario's `dispatch.host` (`mac` or `linux`). The scenario's
`dispatch` object carries `request_id`, `host` and `payload`; the job id is
`place-<request_id>`. Retrying a request id returns the queued job and adds
none, even after proofs expire; reusing an id with a different host or payload
fails. No qualifying route means exit 1, a reason list and an empty queue.
Over-budget, unproven, expired, unavailable and busy routes are all refused
this way. Placement is enforced at dispatch: an assistant without an exact,
unexpired, verified passing proof for every requested operation is never placed.

## Free-first ordering

Rank qualifying routes by complete verified cost, so an assistant whose route
costs zero (for example Instinct or Dot on an existing subscription) always
precedes a paid one that fits the budget. Preference, assistant cloud,
personal host, cmux and stable IDs only break ties. A priced route needs an
explicit budget; unknown cost never qualifies.

## Machine setup and refresh

Setup records the chosen assistants and tools at a pinned commit. Refresh is
a new setup run against a newer commit, or a new capability proof for the
same one. Prefer the assistant's own cloud, then a personal machine; use a
cmux cloud machine only as the fallback when the personal machine is busy,
unreachable or lacks proof. Each fallback needs its own proof and counts its
own cost. Never fall back to an unproven route.

## Handbook repository

The operator's own Git repository may hold `mairon/handbook.json` beside the
catalog, read at the same pinned commit under the same blob rules:

`{"version":1,"tools":[{"tool":"repo.git","guidance":"..."}],"repos":[{"repo":"org/name","rules":["..."]}]}`

Tool entries must name registered tools, once each. A missing handbook is
allowed; an invalid one fails the command. The loader only reads text and
emits it under `handbook`; it executes nothing.

## Per-repo workflow rules

`repos` entries hold the workflow rules a worker follows in that repository,
such as how to open and label pull requests, which checks to run and what
needs human approval. Keep rules short, one instruction each. They are
guidance for the assistant; they never widen a grant or skip a proof.

## Proof plan

Run the locked offline Rust suite, formatting and Clippy with warnings denied.
Exercise the compiled CLI against a real Git repository containing the example
catalog. Compare selection with a host charge, without the charge and after
receipt expiry. Exercise both personal-host and cmux saturation, verify that a
Mac-only operation selects the eligible Mac, and verify that stale route
ranking evidence never invokes the legacy class order. Check that an
abbreviated SHA-256 commit fails. Record the commit, input hashes, commands,
exit codes and output.

## Mock and visual scope

This command emits JSON and changes no rendered interface. No visual mock is
needed. The catalog and scenario examples are the interface fixtures.
Simulation is deliberate because the product being tested is a preview.
Git reads and CLI output must be real. Fixture assertions do not prove access.

## Risk

Inaccurate prices and fabricated verification flags can mislead an operator.
Treat the entire result as advisory. Require a trusted local repository and a
complete local object store. Keep credentials outside the catalog and scenario.
Malformed input fails the whole request. Inspect the exit status before use.
