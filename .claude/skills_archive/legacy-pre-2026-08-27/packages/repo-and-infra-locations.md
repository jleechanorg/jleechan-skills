---
name: repo-and-infra-locations
type: reference
---

# Repository and Infrastructure Locations

## Key repositories

| Repo | Local path | origin | upstream |
|---|---|---|---|
| jleechanorg/jleechanclaw (orchestration) | `~/.hermes` | `jleechanorg/jleechanclaw` | — |

## Port assignments — NEVER pick random ports

All local dev server ports are documented in `~/.bashrc` under `# PORT DOCUMENTATION`. Before choosing a port:
1. Read `~/.bashrc` to find the assigned port or available range
2. Use the env var if one exists (e.g., `WORLDCLAW_PORT=9400`, `REDIS_PORT=6379`)
3. If unassigned, pick from an unallocated range and add the assignment to `~/.bashrc`
4. **Never hardcode 3000, 8080, or other common defaults** — they collide

Key: 2000 (AI Universe), 3000-3099 (AI Universe frontend), 6000-6101 (Conversation MCP), 8080 (Firestore emulator), 8765 (MCP Agent Mail), 9010 (Mission Control), 9400-9499 (WorldAI Claw), 10000-11000 (Codex proxy), 45000 (FastMCP).

## ~/.hermes/ is a live repo — no direct edits (PR required)

**Do NOT directly edit files in `~/.hermes/`**. Edit in worktree → commit → PR → merge → `git pull`. Exceptions: `config.yaml` (via `hermes config set`), `cron/jobs.json` (live job mgmt), emergency hot-fixes.

## Config file locations

- **Claude Code global config**: `~/.claude/CLAUDE.md`
- **Codex global config**: `~/.codex/AGENTS.md`
- **Hermes agent model config**: `~/.claude/skills/hermes-models.md`
