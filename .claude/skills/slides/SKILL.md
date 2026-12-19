---
name: slides
description: Build, polish, and fix live-talk slide decks (HTML -> editable PPTX / Google Slides) using a high-contrast dark/light visual system and Google Slides layout/overlap rules. Triggers on /slides, make slides, build deck, fix slides, format slides, slide layout, slide overlap.
---

# Slides: Live-Talk Deck Authoring & Google Slides Layout

Use this skill for both:
1. **Building new live-talk presentations** (HTML `1920x1080` -> editable `.pptx` / Google Slides via `html2pptx.mjs` or `python-pptx`), following a clean high-contrast dark/light visual system.
2. **Fixing and formatting existing Google Slides** (overlap detection, transform-safe repositioning, `.pptx` conversion, and visual verification).

---

## Part 1: Building Live-Talk Decks

### 1. Narrative Structure & Pacing (Mandatory)
Every live-talk deck should follow a clear visual rhythm alternating **Dark (`#0B0B0C`)** and **Light (`#FFFFFF`)** surfaces:
1. **Split Dark Cover (`#0B0B0C`, <= 15 words):** Left `660px` rail with a bold accent mark; right pane with mono eyebrow, giant 2-line title (`96–140px` white + yellow) placed in **one single textbox** with two paragraphs (so Google Slides font wrapping can never make line 1 collide with line 2), and one metadata line (`subtitle · speaker · duration`). Never put KPI boxes or paragraphs on the cover.
2. **Clean Horizontal Agenda (`#FFFFFF`, ~55 words):** Eyebrow + takeaway headline (`76–84px`) + **3–4 full-width rows** (`[accent bar] [01 mono] [Title] [1-line description] [X MIN]`). Establish context and pacing before diving in.
3. **Split Dark Section Dividers (`#0B0B0C`, 20–35 words):** Left `660px` rail with giant `520px` yellow mono numeral (`01`–`04`); right pane with `PART 01 / 04`, `104px` section title, and 1-sentence subtitle.
4. **Sparse Light Content Slides (`#FFFFFF`, 1 idea per slide):** Use 2-col contrast, 3-col pillars, 2x2 grid, or Before -> Platform (`#0B0B0C`) -> After flow. Separate **"What we can say"** (white) vs. **"What we cannot say"** (soft red `#FDE8EC`) when calibrating statistical or partial evidence.
5. **Dark 3-Card Wrap-Up (`#0B0B0C`, ~65 words):** Three numbered translucent cards (`01`/`02`/`03`) + bottom footer line.

### 2. Editorial Ceilings & Writing Quality (Hard Limits)
- **Median words / slide:** `55–80` words (hard max **<= 110 words** on standard slides; allow up to ~140 only when zero-context explanation genuinely requires it).
- **Context over telegraphic cutting:** Never let word-count targets strip away zero-context explanation or turn slides into disconnected fact fragments. Plain, natural human sentences that stand on their own beat terse buzzword fragments; keep narrative flow aligned to the user's approved outline.
- **Human writing & zero jargon (`/writer`, `/humanizer`):** Zero em dashes (`—`), zero AI clichés, and zero unexplained internal ticket IDs or unrequested implementation jargon unless the user explicitly asks for them. Expand non-obvious acronyms or internal terms (e.g., `TTFT`, `BYOK`, `Repeat 1` instead of `R1`) on first use on the slide itself, not only in speaker notes. Prefer user-facing stories over internal engineering trivia.
- **Statistical & cross-slide rigor gates:**
  - For model accuracy, name the test and report the measured difference and its uncertainty. If the evidence does not establish a difference, say so. Use "matched" only when the evidence supports equivalence within a stated margin. Compare cost or latency separately.
  - Keep recurring metrics consistent across slides (same suite, model version, and denominator; if comparing across suites, state the scope explicitly on-slide).
  - Verify causal timelines ("kicked off", "until X launched") against dates on later slides, and explicitly address any spend/traffic data that cuts against the headline.
  - Before finalizing, diff the finished slides against the approved outline so high-value points are never silently dropped.
- **Cards / slide:** `2–3` (max `4` in a 2x2 grid). Avoid box-itis (`< 12` shapes per slide).
- **Bullets / card:** `<= 3` bullets per card, concise statements that remain self-contained.
- **No walls of prose on slides:** Move extended caveats, exact dates, and Q&A prep into `<template data-speaker-notes>` (HTML) and PPTX presenter notes (`35–75` words/slide).
- **Assertion titles, never topic labels:** `"Prompt-cache hit rate is a serving SLI."` instead of `"Caching"`. Never draw decorative accent underlines under titles.

### 3. Visual System (`1920x1080` HTML = 2x `960x540pt` PPTX)
- **Palette:** Obsidian `#0B0B0C`, Pure White `#FFFFFF`, Neutral Card `#F9F9FA` (`1px solid #E7E8EA`, `20px` radius), Primary Ink `#1F1F20`, Secondary Ink `#646567`.
- **High-contrast yellow `#FFFC00` (disciplined accent):** Reserved strictly for the `16x16px` kicker square, giant divider numerals, `56x3px` rules, and at most **ONE** highlighted card border (`2px solid #FFFC00`) per slide.
- **Semantic tag pills:** Green `#159D36`/`#E8F7EC`, Blue `#0072B8`/`#E6F5FF`, Red `#C90324`/`#FDE8EC`, Amber `#9A5B00`/`#FFF4E0`.
- **Surface restraint:** Keep light content slides clean; never tack ad-hoc dark footer banners onto light slides. Follow the established surface/card hierarchy.
- **Typography (Google-Slides-native fonts only):** Never use macOS-only fonts like `Avenir Next` in `.pptx` exports destined for Google Slides (Google Slides silently falls back to a thin regular font, losing bold hierarchy). Use `'Montserrat', sans-serif` (Bold `700`/`800`, `-0.02em` tracking, `0.98` lh) for headlines, `'DM Sans', sans-serif` for body, and `'IBM Plex Mono', ui-monospace, monospace` for uppercase kickers, numerals, and pills.
  - Content H2: **`68–84px` (`34–42pt`)**; account for `Montserrat`'s ~12% wider metrics by sizing 50+ char single-line headlines at **`48–56px` (`24–28pt`)** so they never wrap into cards.
  - Card titles: `26–36px` (`13–18pt`)
  - Body bullets: **`24–28px` (`12–14pt`)**, hard floor `24px` (`12pt`)
  - Margins: `96px 120px` (`0.67" T/B, 0.83" L/R`)

### 4. Export, Drive Hygiene & Mandatory Visual QA Pipeline
1. Author `1920x1080` self-contained HTML slides with `<template data-speaker-notes>` (real HTML text + div bars so shapes stay editable). Keep multi-line cover titles and paired card headings in single textboxes with multiple paragraphs rather than stacked sibling boxes.
2. Export to editable `.pptx` via `html2pptx.mjs` or `python-pptx` at exact `pt = px / 2` scale preserving speaker notes.
3. **Drive folder, in-place updates & sharing hygiene:** Never upload internal talks or decks into shared external or vendor Drive folders. Default to My Drive `root` (or an explicit user-named internal folder), verify sharing permissions immediately after upload, and **edit the existing native presentation with targeted `presentations.batchUpdate(presentationId, ...)` requests** for subsequent iterations. Do not upload a converted PPTX over a native deck to make a scoped edit: a Drive upload-and-convert update replaces all contents. Keep the existing file ID and sharing, and re-read changed slides after the update. Use Drive `files.update` for metadata or folder changes, not scoped slide edits.
4. **Mandatory visual QA (both surfaces):** Render every slide to `1920x1080` PNGs in headless Chrome **and** inspect native Google Slides `LARGE` thumbnails (`presentations.pages.getThumbnail(thumbnailProperties_thumbnailSize="LARGE")`) with the Read tool before declaring done. Verify zero overlap, zero clipping, intact bold font rendering, generous whitespace, and readable hierarchy.

---

## Part 2: Fixing & Formatting Existing Google Slides

1. **Convert `.pptx` before Slides API edits:** The Slides API returns `FAILED_PRECONDITION` on Office `.pptx` files. Convert first via Drive API `files.copy()` with `mimeType="application/vnd.google-apps.presentation"`.
2. **Visual inspection first (mandatory):** Export slide thumbnails (`presentations.pages.getThumbnail(thumbnailProperties_thumbnailSize="LARGE")`) and inspect PNGs with Read before and after every edit.
3. **Transform-safe repositioning:**
   - Always read current `scaleX`, `scaleY`, `shearX`, `shearY`, and raw EMU size (`1 pt = 12700 EMU`, `1 in = 914400 EMU`) before moving elements.
   - Use `applyMode: "ABSOLUTE"` with the full transform dict (never `RELATIVE_TO_CURRENT_TRANSFORM` on lines, and never set `scaleX=1, scaleY=1` on scaled images).
   - Standard 16:9 Slides canvas is `1440 x 810 pt` (`960 x 540 pt` in 13.33"x7.5" PPTX exports); keep `25–30pt` bottom margin.
4. **Workspace image insertion constraint:** If Google Workspace enforces `publishOutNotPermitted` (Drive files cannot be made public), `gslides_insert_image` fails on Drive URLs. Generate local images with system `python3` (PIL) and upload directly via Slides UI (`Insert > Image > Upload from computer`).
