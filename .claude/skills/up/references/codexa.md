# codexa

- Create Git worktrees only via `diskm worktree-new` under `~/.worktrees/<repo>/<name>`. Verify the location.
- Use `diskm scratch-new <repo> <purpose> --kind <kind>` for disposable runs (choose `build`, `evidence` or `scratch` for review copies). Finish with `diskm scratch-finish <path> completed` or `abandoned`. Use `diskm scratch-dir tmp` for small temporary files. Never put workspaces in `/tmp` or remap `TMPDIR`.
- Keep durable reports in `~/roadmap/` and agent state in your home directory. Preserve unrelated work and confirm the exact target and authorization before destructive cleanup.
- Only on request or when the task needs it, read the relevant `SKILL.md` under `~/.claude/skills/` or the repo’s `.claude/skills/`, `.codex/skills/` or `.agents/skills/`, or consult the applicable repo `AGENTS.md`. Never preload these files or their catalogs.
