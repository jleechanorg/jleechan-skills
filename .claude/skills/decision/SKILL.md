---
name: decision
description: Generate a self-contained interactive HTML sheet for human-requested decisions with radio buttons, per-media custom text boxes, drag-and-drop image/video attachments, inline images/video, evidence/Gist links, Dark/Light mode toggle, and 3-layer auto-save. Alias /d.
---

# Decision Sheet (`/decision`, alias `/d`)

Use whenever the user asks for visual review or has multiple decisions to answer.

## Required Structure
0. **Always generate via `scripts/build.py` (never hand-splice HTML):**
   Run `python3 scripts/build.py spec.json [--out /path/to/<topic>-YYYY-MM-DD-HHMM.html]`. It enforces the dark/light theme (`decision_theme_v1`), slim single-row mobile bottom bar (`Save & Send Back` + `Copy` + `More ▾`), 3-layer auto-save, per-media text boxes, collapsed `<details class="pr-summary">`, never-overwrite `-vN` naming, required DOM ID checks, and `node` JS syntax verification.
1. **Never overwrite an existing HTML decision file — always create a new one:** Use a unique versioned/timestamped filename under a leased scratch directory (`diskm scratch-dir <topic>`), e.g. `<topic>-YYYY-MM-DD-HHMM.html` (append `-v2`, `-v3` if generating multiple sheets in the same minute). Never overwrite, mutate, or reload a file the user may currently have open or be typing in. Keep all referenced local images/videos beside the HTML using **relative paths** (never cross-directory `file://` paths, which browsers block).
2. **Dark / Light mode toggle at the top, Dark Mode default:** Persist the chosen theme under the shared `localStorage` key `decision_theme_v1` across decision sheets and avoid pure `#000000` (WCAG 2.2 AA/AAA + Material 3 anti-halation + GitHub Primer neutrals):
   - **Dark (default):** `--bg: #0d1117`, `--card: #161b22`, `--input: #010409`, `--line: #30363d`, `--ink: #f0f6fc`, `--muted: #a5b0bd`, `--accent: #e5be6e`
   - **Light:** `--bg: #f7f5f0`, `--card: #ffffff`, `--input: #faf9f6`, `--line: #d1d9e0`, `--ink: #1f2328`, `--muted: #4d5661`, `--accent: #8a5a10`
   - Use readable base typography (`16px / 1.55`) and distinct checked-option borders/fills.
3. **Header summary** listing already-locked decisions separately from open questions (don't re-ask settled items).
4. **Assume zero prior context & show the real diff on every card:** Write as if the reader has zero memory of the chat, branch, or codebase — do **not** squeeze complex trade-offs into one cryptic sentence. Require all four:
   - **Plain-English TL;DR + zero-context explanation (`tldr` + `context`, following `/ds`):** Assume the reader forgot **everything** about the topic. Start with a 1-sentence TL;DR (*"What am I deciding and why does it matter?"*), then include a fuller **3–5 sentence zero-context explanation** (`context`) covering *what happened, who/what is affected, why it surfaced now, and what happens next* — enough for a cold reader to decide confidently without opening Slack, GitHub, or prior chat.
   - **Actual Before → After quote/snippet** for any text, rule, or code-wording decision (never describe an edit abstractly like *"add word X before phrase Y"* — show the real line before and after!).
   - **Concrete real-world example** of what goes wrong under each option (e.g., *"without this word, an AI could skip a login/payment safety check thinking it needs your permission"*).
   - **No unexplained jargon:** Replace or translate CI/git/engineering terms inline (`UNSTABLE` → *"tests still running or one check failed"*, `fail-closed` → *"blocks safely on error"*, `non-draft` → *"marked ready"*, `ER`/`ZFC`/`hold:operator`/PR IDs).
5. **PR cards require visible Prod vs Non-Prod LOC + FULL collapsed `/pr-summary` for EVERY PR:** Whenever a card references one or more PRs, show a compact always-visible LOC delta badge (`Prod +A/−D · Non-prod +X/−Y · Total`) directly under the card header, plus a native HTML `<details class="pr-summary"><summary>Expand full /pr-summary</summary>...</details>` (**never** set `open` by default) containing the **full `/pr-summary` output** (not a 1–2 line summary or bare bullet list of links). Include all applicable sections for **every** PR on the card: *Provenance / Branch / Head / Base*, *Why It Is Needed*, *How It Works*, the **actual diff excerpt** (or key changed lines/files when large), *ZFC / Policy Audit* (when applicable), *What to Review as a Human*, **Verified Evidence / Review Receipts**, and **full additional context** needed to audit the decision cold. When a card groups multiple PRs, either split them into separate PR cards or include a full `<details class="pr-summary">` block per PR.
6. **Every open question card (`<section class="q" data-qid="..." data-title="...">`) includes:**
   - Clear title, short plain-English "where you see it" context, and **inline visuals** (`<img>` / `<video controls preload="metadata">`) when the decision involves UI, art, motion, or layouts.
   - **Links to full raw evidence / GitHub file / unlisted Gist URL** whenever deeper context or source proof exists.
   - **Radio buttons** (`input[type="radio"]`) with one recommended option clearly marked.
   - **Always a custom text box directly underneath EVERY media item (`<img>` AND `<video>`)** — plus beneath radios on text-only cards — never making two images or videos share one box. When a card holds multiple media items, key each textarea uniquely (`data-custom="<qid>-<media-id>"`) so auto-save and Markdown export never overwrite earlier notes.
   - **Drag-and-drop, paste (`Cmd/Ctrl+V`), and `+ Attach media` support for BOTH images AND video (`accept="image/*,video/*"`) inside every custom text box:**
     - Images render as removable inline thumbnails (click to zoom, `×` to delete), compressed via `<canvas>` (max `1280px`) before storing in `localStorage`.
     - Videos render as removable inline `<video controls preload="metadata">` previews (do not blow `localStorage` with multi-MB video blobs — keep them in memory for `Auto-save to Disk File…` / `Download JSON`, warn cleanly if too large for `localStorage`, and save text + filenames in `localStorage` and the URL hash).
     - List `[Attached media: foo.png, clip.mp4]` in `Copy Answers as Markdown`, and surface a clear warning on `QuotaExceededError`.
7. **3-layer auto-save on every click, keystroke, and media attach/remove (debounced ~150 ms + `beforeunload`):**
   - **Layer 1 (`localStorage`):** saves immediately under a unique per-file key with a live timestamped status (`Auto-saved · HH:MM:SS`).
   - **Layer 2 (URL hash `#a=<base64-json>` via `history.replaceState`):** keeps text answers (and attached media filenames, never raw base64 blobs) attached to the URL when copied or bookmarked (skip if >30 KB).
   - **Layer 3 (Direct disk file via `window.showSaveFilePicker`):** `Auto-save to Disk File…` button lets the user pick a `.json` file once so every edit (including attached images/video data URLs or metadata) writes straight to disk for agents to read directly (graceful message if browser lacks the API).
   - Restores from `localStorage` first (keeps attachments when present), falling back to URL hash for text.
8. **Fixed bottom action bar:** `Copy Answers as Markdown` (formats crisp `- **<Title>:** <pick> — *<custom>* [Attached media: ...]` bullets), `Auto-save to Disk File…`, `Download JSON`, `Reset`, and live save status.
9. **Delivery (Tailscale default + local beside it):** Serve the sheet folder on a free localhost port with `scripts/decision-serve.py` and expose it **tailnet-only** via `tailscale serve --bg --https=<port> http://127.0.0.1:<port>` (never Funnel). Share the **Tailscale HTTPS URL as the default link** (phone-ready, works anywhere on the tailnet), and in agent conversations **always show the local `file://` URL right beside it** for speed when the user is on the computer. Open the new file in a background cmux browser tab when in cmux (`--focus false`), verify `document.title`, default `data-theme="dark"`, theme toggle, every `<img>` (`complete && naturalWidth > 0`) and `<video>`, one text box/drop zone directly under every media item, and synthetic `DragEvent("drop")` tests for both `image/*` and `video/*` via `eval`. Never steal focus or reload the user's previous tab.

## Phone-Friendly Delivery (Tailscale Serve, Default)
- Make sheets phone-ready (`viewport-fit=cover`, `>=44px` tap targets, `16px` textarea font to avoid iOS zoom, `env(safe-area-inset-bottom)` on the bottom bar).
- Default delivery serves the sheet folder via `scripts/decision-serve.py` (`GET /<file>`, `GET /health`, `POST /save` writing `<sheet>-<UTC>.json` + `latest.json` inside `<sheet-dir>/answers/`, path-traversal blocked) behind `tailscale serve --bg --https=<port> http://127.0.0.1:<port>` (tailnet-only, never Funnel); fall back to `file://` only if Tailscale Serve is unavailable and say why.
- Wire a `Save & Send Back` button to `POST /save` (fallback to `Copy Answers as Markdown`), verify both `curl` and browser `POST /save` end-to-end, and **text the link via `/instinct` by default** in parallel with showing it in chat (the user may answer via `Save & Send Back` or reply directly on `/instinct`).

## Reading Answers Back
- Accept pasted Markdown from `Copy Answers as Markdown`, downloaded JSON, or the linked disk JSON file directly (inspect any attached `media[]` / `images[]` entries when present).
- Record each confirmed decision in its owning brief/bead before steering lanes.
