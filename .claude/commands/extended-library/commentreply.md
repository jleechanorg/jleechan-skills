---
description: Prepare PR feedback responses using the shared commentreply skill.
type: llm-orchestration
---

# /commentreply

Follow the [canonical reply workflow](../../skills/commentreply/SKILL.md)
from this installation. Use the target repository as the working directory.

Run `/commentfetch PR <number>` for the intended PR first. Read the current
`comments.json` and write `responses.json` in the same Scratch cache directory.
Each item in the `responses` array pairs a fetched `comment_id` with its
`reply_text`, outcome (`response`) and `tracking_reason`. The canonical guide contains the file locator and JSON example.

This alias grants no posting permission. For a draft, stop before publication.
