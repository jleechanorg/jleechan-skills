# Shared policy sync for configured homes

**Goal.** Edit one shared policy and keep each CLI’s combined startup Markdown below 200 lines. Preserve the isolated codexa guide.

**Non-goals.** Fresh installation, changing launcher settings, resolving custom loaders, and parsing arbitrary Markdown are outside this workflow.

**Acceptance.** Refresh the marked blocks in regular Codex and Gemini guides. Add or update a block in the existing OpenCode guide. For configured Cursor and Hermes homes, generate an always-on rule and a single guide line respectively. Each points to the shared source with its current digest. Preserve local text and links, back up each existing destination separately and count linked Hermes aliases once. Count the standard files before writing, including Claude’s expanded import, active overrides and always-on rules. Check the Gemini byte limit. Compare the shared source hash across hosts.

**User story.** A maintainer edits the shared source once per host, runs sync, and verifies that the full and minimal Codex profiles stay separate.

**Proof.** In a configured test home run `python3 ~/.claude/skills/up/scripts/sync_shared_policy.py --check --json`. Missing projections must return status 1 and leave files unchanged. Run without flags to apply, then repeat the check for status 0, the source digest, per-runtime totals and an empty errors list. A second apply must leave every byte unchanged. Exercise collisions and budget failures before writing. Compare host reports and check fresh Mac prompt inputs separately.

**Mock exemption.** There is no graphical UI. Fixtures prove file behavior only.

**Risk.** Extra imports, unusual links, custom homes and externally configured instructions need a separate audit. Restore the printed backups if a later write fails. The helper does not provide a transaction across files.
