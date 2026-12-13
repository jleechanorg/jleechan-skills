# Offline assistant placement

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
proof. A newer verified denial takes precedence. Prefer the lowest complete
cost, then a preferred assistant, its cloud, personal machines and cmux.
A priced route requires a sufficient explicit scenario budget. Return no
selection when none qualifies. Every placement returns dispatch disabled.

## Proof plan

Run the locked offline Rust suite, formatting and Clippy with warnings denied.
Exercise the compiled CLI against a real Git repository containing the example
catalog. Compare selection with a host charge, without the charge and after
receipt expiry. Check that an abbreviated SHA-256 commit fails. Record the
commit, input hashes, commands, exit codes and output.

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
