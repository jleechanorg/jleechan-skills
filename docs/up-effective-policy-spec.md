# Effective CLI startup policy

## Outcome
Keep one shared instruction owner. Check each CLI’s combined shared startup Markdown, including imports, selected overrides and always-on rules. Use the stricter existing limit of fewer than 200 lines. Keep Gemini below 24,000 bytes per file.

## Non-goals
Do not change permissions, models, credentials, project guidance, service lifecycle or session history. Keep intentionally minimal profiles separate. On-demand references, personal memory, project content and skill catalogs are outside the shared startup budget.

## Acceptance
Resolve the active home files before editing. Detect an unexpected home-root guide, missing required pointers, over-budget combinations and mismatched shared policy across configured peers. Preserve platform-specific runtime instructions. Validate both generated files and effective startup inputs.

## User stories
A maintainer changes a universal rule once. Claude imports it, the standard Codex and Gemini projections stay synchronized, and Pi follows the shared link. The maintainer can distinguish a compact override from its generated fallback, protect an isolated profile and diagnose a stale peer.

## Proof plan
Exercise the checker against fixtures and two installations. Compare captured startup instructions, check before/after read-only behavior and authority boundaries, and verify that repository guidance stays available in the normal profile. Check portable installation, review scoped diffs, and verify installed bytes.

## Mock exemption
This is a text configuration and command-line change. No graphical interface is involved.

## Risk
Hidden overrides and stale duplicate files can silently defeat synchronization. A line count does not prove semantic equivalence. Keep backups, review each adapter, and report unverified runtimes separately.
