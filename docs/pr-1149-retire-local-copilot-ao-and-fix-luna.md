# Retire local Copilot and AO dispatch; use the PR's actual base in Luna

## Outcome

Remove the retired local `/copilot` and Agent Orchestrator (AO) launch, steering and related install/export routes, including the Hermes MiniMax AO launcher. Existing orchestration guidance keeps task preparation and reports a missing execution route instead of launching a replacement. Luna reports the base GitHub supplies for each PR, rather than assuming `main`.

## Non-goals

No changes to GitHub Copilot or the standalone PR comment tools, shared libraries, unrelated agents, or generic monitoring. Existing historical archives remain available and retired records can be archived. This change does not run the exporter on a real home directory; update installed copies, credentials, worktrees, or running services; add a `/smoke` shortcut; or merge or deploy anything.

## User stories

- As a PR operator, I see the actual conflict target for a release PR and get no guessed target when GitHub omits it.
- As a skills maintainer, I can export from a fixture representing an older Linux home and install either profile without restoring retired dispatch. I can still fetch, check, and reply to PR comments through the standalone tools.

## Acceptance and expected evidence

1. **Luna.** Run the actual CLI entry point with synthetic GitHub responses only: `python3 .claude/skills/luna/scripts/audit_prs.py --repo acme/widgets --hours 8`. Return two stale conflicts, both with `headRefName: "fix"`, one with `baseRefName: "release/2026.12"` and the other with no `baseRefName`. The list request includes that field; exit is 0. Expected conflict lines:

   ```text
       Branch: fix | Base: release/2026.12 | Action: review conflicts, then rebase onto origin/release/2026.12
       Branch: fix | Base: unavailable | Action: review conflicts; rebase target unavailable (missing GitHub baseRefName)
   ```

   No `origin/main` fallback. With `--json`, the corresponding `baseRefName` values are `"release/2026.12"` and `null`. Review prompts and saved reports use the actual base or say it is unavailable; this audit does not rebase, write to GitHub, or launch a worker.
2. **Old Linux export.** Feed synthetic relative paths through the actual exporter predicates. Omit `commands/copilot.md`, `commands/copilotc.md`, `commands/extended-library/copilot-expanded.md`, `skills/copilot/SKILL.md`, `skills/copilotc/SKILL.md`, `skills/copilot-expanded/SKILL.md`, `skills/copilot-backup-v1/SKILL.md`, and retired Hermes AO package/import paths. Keep the shared `commands/_copilot_modules/` helpers, `commentfetch`, `commentcheck`, `commentreply`, and generic monitoring. An older imported copy must not supersede protected canonical guidance. Verify omission and preservation without invoking a real export.
3. **Install and command closure.** Run the existing installer contract with no profile flag and with `--all`, each in a fresh isolated fixture. Both exit 0; the default matches the curated profile, full install matches the active catalog, retired local commands and packages are absent, and standalone comment and generic monitoring controls remain. The Claw shell fixture exercises option parsing and resolved skill text while refusing gateway, Slack and AO execution.

## Proof plan

Retain terminal or CI receipts for the release/missing-base fixtures, shell export controls, and default/full installer and command-closure tests. The implementation head `ad12f5457caae4cbe3f6d64f3e7ba18e08ed409c` has a passing [contract run](https://github.com/jleechanorg/jleechan-skills/actions/runs/50583407919); keep it pinned as implementation evidence and check the documentation head's applicable status separately. Do not treat predicate checks as a real rsync export or an installation on a user's computer.

## Mock exemption

No rendered UI, asset, or responsive layout changes. A visual mock is not applicable; the CLI fixtures and filesystem path controls above define the expected evidence.

## Risk

Stale installed copies could restore retired aliases, and indiscriminate removal could break shared comment tooling or monitoring. Keep exclusions scoped to retired routes, preserve shared and historical files, and cover both omission and preservation. Missing GitHub metadata must withhold advice rather than silently change the rebase target.
