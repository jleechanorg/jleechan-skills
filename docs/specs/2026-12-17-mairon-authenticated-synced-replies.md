# Authenticated Synced Reply projection

## Outcome
The desktop Synced Reply resolver can link an eligible child to its exact logical parent when an authenticated latest response and currently displayed rows prove both sides. It can expose a Reply target independently of whether the page contains a valid relationship between two independently eligible rows.

## Non-goals
This slice does not change stock Messages, register a transport provider, wire the composer or viewport, send a real message, alter saved data, deploy or install. A receipt-shaped response without the configured authenticated transport is not production proof.

## Acceptance
- The negotiated latest response, request, scope, lane revision, epoch and visible matching native rows agree. An opaque token cannot be replaced with a differently parsed body, forged or copied token, earlier request, or a changed pairing.
- Ambiguous real row, logical identity or seal duplicates are rejected. Synthetic placeholder aliases do not suppress an otherwise valid canonical row. A withdrawn, stale, retracted or uncertain row has no affected Reply target.
- Missing or invalid final snapshot or a scope mismatch returns ordinary flat rows with no capabilities. Invalid individual edges never create nesting; unrelated valid Reply targets may remain.

## User story
When an authenticated provider eventually supplies the current reply evidence, a person opening their conversation can eventually reply to the intended parent without a cached or inferred relationship sending the reply elsewhere. This PR proves the isolated projection, not that the feature is active.

## Proof plan
Use an exact-source desktop typecheck/build and tests for real vs synthetic aliases, render-time body substitution, stale/malformed scope and snapshots, conflicting or cyclic edges, and a positive exact parent. Use an unchanged-behavior control for the regressions. Run any applicable CI and obtain independent source and closing review at the verified candidate.

## Use of fixtures
Use local synthetic wire, transport and transcript fixtures only. A configured real provider, scope establishment, authenticated delivery and any rendered UI proof belong to a separate integration. No live call is needed to verify this deliberately unwired boundary.

## Risk and recovery
A stale or forged role in an untrusted page could target the wrong row. Fail closed without logging transcript content, keep the existing page and native quote behavior intact, and never infer pairing or authority from syntax. If this slice is withdrawn, the existing unwired stock view is unaffected.
