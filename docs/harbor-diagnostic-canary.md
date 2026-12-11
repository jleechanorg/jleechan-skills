# Harbor diagnostic canary

## Purpose

A diagnostic canary exercises one frozen, constructed, access-only baseline
attempt and records whether its output passes Harbor's existing release and
independent grading checks. It provides a debugging observation for the named
case.

## Non-goals

A single canary does not estimate recurrence, compare a treatment, establish
causality, or characterize a population. It does not authorize a retry or a
second case.

## Manifest contract

The manifest must declare `purpose` as `diagnostic-canary`, use the existing
constructed access-only Codex runtime, and set both arm trial counts to one.
The runtime concurrency must be one. The purpose enters the case digest, so
the packaging record, exact source reviews, qualification receipts, and case
selection bind this diagnostic intent.

## Frozen launch policy

The selected case entry in `experiment-launch-policy.v1` must match the exact
baseline arm, runtime, one-attempt count, and `purpose: diagnostic-canary`.
Changing or omitting any value fails policy validation. Existing manifests
without a purpose retain their five-attempt minimum and their current hashes.

## Execution

The plan exposes only a baseline command for this mode. Treatment launch and
collection remain unavailable. The access-only credential, native execution,
artifact release, and cleanup checks continue through the existing path.

## Collection

Withheld output or fewer than one independently valid trial produces
`INCOMPLETE`. One fully validated trial produces `CANARY_COMPLETE` and includes
`purpose: diagnostic-canary`. Record the trial evidence and measured usage
against the user-authorized $10 total spend ceiling. Never describe this status
as reproduced, not reproduced, fixed, or a cohort result.

## Proof and risks

Before the canary, run credential-free offline qualification on the exact frozen
case, adapter, images, and policy, including native execution, release, cleanup,
and collection. Retain the offline receipts and exact hashes. A live attempt
that is incomplete remains recorded as incomplete; the canary does not create
permission for a replacement attempt.
