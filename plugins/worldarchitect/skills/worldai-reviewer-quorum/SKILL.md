---
name: worldai-reviewer-quorum
description: WorldArchitect.AI reviewer quorum rule for the WorldAI backend and frontend repositories, opt-in through the worldarchitect plugin.
---

# WorldAI reviewer quorum

Applies only to the WorldAI backend (`worldarchitect.ai`) and frontend (`worldai_frontend`) repositories. The generic `/advice` skill keeps the default: in every repository, two independent full-scope reviewers satisfy the two-reviewer quorum.

- Dots (the authorized ChatGPT Dot accounts, collectively) and Instinct are two distinct reviewer classes, so one Dot vote plus one Instinct vote is two independent reviewers and also two distinct classes.
- In the WorldAI backend and frontend, two distinct reviewer classes are required only for a risky PR or a PR exceeding 150 production LOC (added + deleted production lines, counted as the repository's own instructions define). A WorldAI PR that is neither risky nor over 150 production LOC needs only two independent reviewers.
- Risky means the repository's gated or high-risk classes where defined, otherwise the high-risk row of the shared [pr-lifecycle review routing](https://github.com/jleechanorg/jleechan-skills/blob/main/.claude/skills/pr-lifecycle/review-routing.md#review-obligations-by-changed-claim-and-risk): security, permissions, approval or merge authority, destructive operations, credentials, shared or game-state integrity, prompt/schema contracts, and deploy, signing or release controls.
- Where the repository's own `AGENTS.md` states this rule, that repository-local text governs. Stricter repository, reviewer-route, evidence, or user requirements still bind.
- This rule changes review counting only and grants no merge authority.
