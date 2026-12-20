---
name: repo-and-infra-locations
description: Template for looking up this machine's repository checkouts, port assignments, and Hermes edit rules from machine-local configuration
type: reference
---

# Repository and Infrastructure Locations (machine-local template)

This skill does not ship anyone's inventory. Each operator records their own
locations in machine-local configuration, and the agent reads them at run time.
When a value is missing, report `<VAR> not configured` and stop; never guess a
path, host, or repository.

## Where the values come from

1. Environment variables from the shell profile, or from the optional user-owned
   file `${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/env` (source it if present;
   never write it):

   ```bash
   [ -f "${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/env" ] &&
     . "${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/env"
   ```

2. Values derived from the current repository (`git rev-parse --show-toplevel`,
   `gh repo view --json nameWithOwner -q .nameWithOwner`).

| Variable | Meaning | If unset |
|---|---|---|
| `HERMES_HOME` | Hermes agent home (a live git checkout) | `$HOME/.hermes`; skip Hermes steps when absent |
| `CLAUDE_HOME` / `CODEX_HOME` | Agent homes | `$HOME/.claude` / `$HOME/.codex` |

## Port assignments — never pick random ports

Keep your port map in one machine-local place (for example a commented
`# PORT DOCUMENTATION` block in your shell profile, or a file under
`${XDG_CONFIG_HOME:-$HOME/.config}/`). Before choosing a port:

1. Read that port map and use the assigned port or range.
2. Prefer an existing `<SERVICE>_PORT` environment variable when one is set.
3. If the service has no assignment, pick from an unallocated range and record it
   in the same machine-local map.
4. Never hardcode common defaults such as 3000 or 8080; they collide.

If no port map exists on this machine, say so and ask the operator before
binding a port.

## `$HERMES_HOME` is a live repository — no direct edits

When `$HERMES_HOME` is a git checkout, do not edit its tracked files in place.
Edit in a worktree, commit, open a PR, merge, then `git -C "$HERMES_HOME" pull`.
Exceptions: settings changed through `hermes config set`, live scheduler state,
and emergency hot-fixes the operator explicitly approves.

## Config file locations

- **Claude Code global config**: `${CLAUDE_HOME:-$HOME/.claude}/CLAUDE.md`
- **Codex global config**: `${CODEX_HOME:-$HOME/.codex}/AGENTS.md`
- **Hermes agent model config**: the `hermes-models` skill, if installed
