# Prove an agent-request role in a current row receipt

## Outcome
An authenticated provider may attest an agent-request role on one exact current row. The relay emits optional role evidence only when that event, its logical and physical row identity, its scope and the existing sealed row receipt all agree.

## Non-goals
No provider configuration, content heuristic, desktop or native collapse, real chat change, stored role migration, account access, or release. Stock transport gets no positive role evidence.

## Acceptance
The stable same-row receipt is unchanged if the role changes or disappears. Current unique matching provider metadata can include the separately bound role seal. Missing, inconsistent, retired, ambiguous, retracted or foreign evidence emits no role. HTTP callers and message prose cannot supply a role.

## User story
A future renderer can collapse only a verified agent-request body, without treating a manual message as an automation card or hiding status and actions. This slice supplies the relay contract, not the renderer.

## Proof plan
Run exact relay contract tests with an authenticated fixture observation and baseline cases for untrusted text, duplicate events, epoch drift, retracted rows and injected HTTP metadata. Use a wire-level control that omits the optional field and fails the positive test. Retain any applicable CI and independent source review. Real provider and renderer integration require their own recorded proof.

## Use of fixtures
Use a synthetic, local configured fixture source; it cannot assert that a production provider exists or that an actual transport supplied a role. No transport secrets or writable user state are needed.

## Risk and recovery
Stale role evidence could hide a normal message. Never store it as an enduring row default, treat ambiguity as ordinary display, and require a fresh matching authenticated response in future consumers. Omitting the optional field retains compatibility.
