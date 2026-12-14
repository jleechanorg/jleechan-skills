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

This release never contacts assistants, launches jobs, repairs a host or
approves spending. Live signatures, account enrollment, the complete handbook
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
none qualifies. Every placement returns dispatch disabled.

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
