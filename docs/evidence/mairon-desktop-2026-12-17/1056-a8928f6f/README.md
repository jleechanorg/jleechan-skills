# Exact base and candidate, PR #1056

Before source/build `0c49ba76e0d0d451302d6a96f3c4393bd85f1b3a`; after `a8928f6f27b8a19d622e87e5da338af2ca89de13`. Both normal Chromium/Vite builds use one matching localhost synthetic UI fixture with identical transcript quote, truncated relay row, ambiguous restored target, and keyboard Enter. No live external attempts, no sent messages. The baseline jumps to the original in the transcript; the candidate opens an isolated thread, displays clipped text with an ellipsis and without a link, still shows a complete URL as a link, and refuses the ambiguous composer target. Escape returns focus. The compared movie frames only show this visible journey, not the separate selected-main-quote browser regression or actual delivery. Each original is full continuous MP4/H.264; adjacent inline GIF is an uncut rendition of that same original, 84/80 decoded frames before/after, 1280x1020. The standalone checks and clips from previous candidate heads are historical and not part of this governing visual pair.

- [Before MP4](before.mp4) and [inline rendition](before-inline.gif)
- [After MP4](after.mp4) and [inline rendition](after-inline.gif)
- [SHA-256 manifest](SHA256SUMS), [before observations](before-result.json), [after observations](after-result.json)
