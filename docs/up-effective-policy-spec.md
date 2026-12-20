# Shared policy sync for configured homes

**Goal.** Edit one shared policy and keep each CLI’s combined startup Markdown below 200 lines. Preserve the isolated codexa guide.

**Non-goals.** Fresh installation, changing launcher settings, resolving custom loaders, and parsing arbitrary Markdown are outside this workflow.

**Acceptance.** Refresh the marked blocks in regular Codex and Gemini guides. Add or update a block in the OpenCode guide. For configured Cursor and Hermes homes, generate an always-on rule and a single guide line respectively. Each points to the shared source with its current digest. Preserve local text and links, back up each existing destination separately and count linked Hermes aliases once. Count the standard files before writing, including Claude’s expanded import, active overrides and always-on rules. Check the Gemini byte limit. Compare the shared source hash across hosts.

**User story.** A maintainer edits the shared source once per host, runs sync, and verifies that the full and minimal Codex profiles stay separate.

**Proof.** In a configured test home run `python3 ~/.claude/skills/up/scripts/sync_shared_policy.py --check --json`. Missing projections must return status 1 and leave files unchanged. Run without flags to apply, then repeat the check for status 0, the source digest, per-runtime totals and an empty errors list. A second apply must leave every byte unchanged. Exercise collisions and budget failures before writing. Compare host reports and check fresh Mac prompt inputs separately.

**Mock exemption.** There is no graphical UI. Fixtures prove file behavior only.

**Risk.** Extra imports, unusual links, custom homes and externally configured instructions need a separate audit. Restore the printed backups if a later write fails. The helper does not provide a transaction across files.

## Expected CLI exchange for configured homes

Use the disposable home from `SharedPolicyTests.setUp` and run one successful
sync before creating the empty directories `.cursor`, `.hermes/workspace` and
`.config/opencode`. The source is exactly `shared\n`. The three destination
files below are absent. All other fixture bytes must remain unchanged.

Run the following from the repository with HOME set to the fixture.
There is no stdin. The first check exits 1 without writing. The remaining
commands exit 0. Each prints one JSON document. Only the first apply reports
a new backup directory on stderr (`Backups: <generated directory>`).

```sh
python3 .claude/skills/up/scripts/sync_shared_policy.py --json --check
python3 .claude/skills/up/scripts/sync_shared_policy.py --json
python3 .claude/skills/up/scripts/sync_shared_policy.py --json --check
python3 .claude/skills/up/scripts/sync_shared_policy.py --json
```

Expected stdout for the first check

```json
{
  "lines": {
    "Claude": 2,
    "Main Codex": 4,
    "codexa": 6,
    "Gemini and AGY": 4,
    "Pi": 1,
    "Cursor": 0,
    "Hermes": 0
  },
  "shared_sha256": "cf99975aa7995fad86fae7f3b0905143f30a52501944dff26002afc99c3b8419",
  "errors": [
    "stale block: .cursor/rules/shared-policy.mdc",
    "stale block: .hermes/workspace/AGENTS.md",
    "stale block: .config/opencode/AGENTS.md"
  ]
}
```

Expected stdout for each remaining command

```json
{
  "lines": {
    "Claude": 2,
    "Main Codex": 4,
    "codexa": 6,
    "Gemini and AGY": 4,
    "Pi": 1,
    "Cursor": 4,
    "Hermes": 1,
    "OpenCode": 3
  },
  "shared_sha256": "cf99975aa7995fad86fae7f3b0905143f30a52501944dff26002afc99c3b8419",
  "errors": []
}
```

The first apply adds only these files. Values are exact UTF-8 content
represented as JSON strings. Both later commands preserve the full inventory.

```json
{
  ".cursor/rules/shared-policy.mdc": "---\nalwaysApply: true\n---\nRead and apply ~/.claude/SHARED.md (SHA256: cf99975aa7995fad86fae7f3b0905143f30a52501944dff26002afc99c3b8419).\n",
  ".hermes/workspace/AGENTS.md": "Read and apply ~/.claude/SHARED.md (SHA256: cf99975aa7995fad86fae7f3b0905143f30a52501944dff26002afc99c3b8419).\n",
  ".config/opencode/AGENTS.md": "<!-- BEGIN SHARED: ~/.claude/SHARED.md -->\nshared\n<!-- END SHARED: ~/.claude/SHARED.md -->\n"
}
```
