# Custom agents in this directory

Reference only; this file has no agent frontmatter so it does not register as an agent type. Each other `.md` file with frontmatter is an agent, selected by `subagent_type`, and its own file is the source of truth for its behavior.

## Rules across agents

- External consultants must run the real external CLI or tool and report a failure; never substitute their own analysis.
- `testexecutor` collects evidence only, with no pass/fail judgment. `testvalidator` gets no context from it, judges the evidence against the original specification, requires proof files for claims, and its assessment is final in a disagreement.
- The designated PR writer makes file changes; verify PR comment handling with `/commentcheck`.
- `long-runner`'s 10-minute timeout is instruction-based only, not system-enforced.
- Track discovered bugs, regressions and test failures as beads (`br`). `.beads/` is version controlled: never gitignore it, and include its diffs in commits.
