# Core Engineering Tenets & Review Principles

Evaluate changes against these first-principles review triggers. Emit 1–3 concise, pointed questions when concrete triggers fire, and stay silent (`[]`) on routine, focused changes.

---

## 1. Scope Minimalism, PR Splitting, & Native Tooling
- **Radical PR Splitting**: Large diffs (e.g. >400 net new lines of logic or multiple disparate subsystems bundled together) create high review friction and security blindspots. Ask to split into minimal atomic units or stack PRs so security and peers can review easily.
- **Upstream & Native Capabilities**: Never build custom hand-rolled config mergers, packaging wrappers, or complex state machines when the upstream tool, framework, or platform provides native mechanisms or configuration hooks.
- **Default to No Changes**: Push back on speculative wrappers, defensive scaffolding, or local workarounds for problems that belong upstream or in other services.

## 2. Unjustified Defensive Guards, Redundant Layers, & Unexplained Allowlist Entries
- **Uniformity Over Special Cases**: Question defensive conditionals, special-case branches, heuristic string parsing (e.g. delimiter matching), and arbitrary filtering. If a capability or behavior should apply broadly, ask why it is restricted or filtered.
- **No Redundant Responsibility Across Layers**: When a downstream handler, helper, or middleware re-checks flags, bypass conditions, or input/config normalization that an upstream caller, gateway, or framework layer already owns, ask why both layers need it.
- **Justify Every Individual Allowlist / Exception Entry**: Audit each item in an allowlist, integration/provider list, or exception table individually — never rubber-stamp an entry just because it is a known industry term. If any entry's usage or owner isn't obvious and lacks a short inline comment explaining who requested it, ask what it is / who uses it and note that an inline comment citing the owner prevents the question.
- **Unverified Fallbacks & Premature Toggles**: Question fallback branches when the runtime contract guarantees presence, and question adding off-switches or suppressions unless real-world disruption is demonstrated.

## 3. Safe State Mutation, Config Persistence, & Opt-Out Controls
- **Additive Configuration & State Writes**: Automated scripts, migrations, or setup tools modifying shared configs, user settings, or persisted state must compose additively and never clobber existing state.
- **Opt-Out & Rollback Controls**: Automation that mutates developer environments, workflows, or persistent state must provide explicit opt-out mechanisms or safe rollback paths so operators and users can disable or revert changes.
- **Integrity & Atomic Persistence**: Artifact downloaders, state syncers, and config writers must verify integrity (e.g. checksums, schema validation) and write safely before committing changes to disk or storage.

## 4. Ownership Governance, Security Boundaries, & Blast Radius
- **Clear Ownership & Accountability**: Scrutinize changes to critical ownership files (e.g. `CODEOWNERS`), access policies, or sensitive distributed tooling. Question replacing named individual maintainers with broad team aliases on high-risk components.
- **Staged Rollouts & Blast Radius**: Broadly impacting configuration, infrastructure, security policy, or runtime changes must be validated with staged cohorts, canaries, or pilot groups before wide deployment.
- **Closed Security Boundaries**: Security boundaries, input/environment filters, authz rules, and proxies must use explicit allowlists rather than leaky denylists.

## 5. Runtime Assumptions, Cross-Platform Portability, & Failures
- **Host & Runtime Assumptions**: When adding cross-platform scripts, hooks, or runtime tooling, verify interpreter/runtime assumptions (e.g. legacy vs modern versions, path resolution order) across all supported target platforms.
- **Failure Propagation**: Verify that multi-step pipelines, installations, or build workflows handle failure cleanly without leaving partial or inconsistent state.
- **Single Source of Truth**: Eliminate duplicate configuration, environment, or path manipulation logic across wrappers and modules by extracting clean shared helpers.

## 6. Verification Proof, Integration Testing, & Error Messaging
- **Visual & UI Verification**: For UI modifications, visual adjustments, or layout changes, ask for screenshot proof or visual validation.
- **Cross-Backend & Integration Smoke Testing**: When modifying core routing, dispatch, serialization, or adapter layers, ask for smoke-test or integration proof across all supported backends, providers, or targets.
- **Actionable Diagnostics & Guidance**: When runtime dependencies, integrations, or local setups fail, surface clear, actionable error messages and remediation or support paths rather than dead-end instructions.
- **Deployment & Tier Semantics**: Question status indicators, rate-limit handling, or quota/billing logic that hardcodes single-tier or consumer assumptions instead of the actual deployment or contract model.

---

## Restraint Gate: When to Return `[]` (Silence)
Return `[]` when changes are routine, focused, and low-risk — and **skip** comments on:
- Platform-standard or managed paths and defaults in environment-scoped helpers (unless the PR claims cross-platform portability).
- Routine documentation improvements, FAQ updates, and documentation pointers.
- Atomic bug fixes with clear intent and accompanying unit tests.
- Small feature additions with dedicated unit tests.
- Routine version promotions, dependency bumps, documented allowlist additions, and routine config or threshold adjustments.
