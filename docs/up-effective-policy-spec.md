# Shared policy sync for configured homes

**Goal.** Edit one shared policy and keep each CLI’s combined startup Markdown below 200 lines. Preserve the isolated codexa guide.

**Non-goals.** Fresh installation, changing launcher settings, resolving custom loaders, and parsing arbitrary Markdown are outside this workflow.

**Acceptance.** Only the marked blocks in the regular Codex and Gemini guides may change. Back them up first. Count the standard files before writing, including Claude’s expanded import, active overrides and always-on rules. Check the Gemini byte limit. Compare the shared source hash across hosts.

**User story.** A maintainer edits the shared source once per host, runs sync, and verifies that the full and minimal Codex profiles stay separate.

**Proof.** Exercise updates and failures in temporary homes. Compare host reports and check fresh Mac prompt inputs separately.

**Mock exemption.** There is no graphical UI. Fixtures prove file behavior only.

**Risk.** Extra imports, unusual links, custom homes and externally configured instructions need a separate audit. Restore the printed backups if a later write fails. The helper does not provide a transaction across files.
