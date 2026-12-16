# Browser transports

Choose the runtime before choosing a browser transport.

| Runtime | Preferred transport order |
| --- | --- |
| Interactive chat app | App browser only in a separate task-owned context; Aside in background mode on an agent-owned profile (aside-browser-default § Background mode) |
| Coding CLI or Bash | Aside in background mode on an agent-owned profile for logged-in reviewer sites; isolated headless Chromium/Playwright otherwise |

Independent review seats must each create a new vendor chat. A CLI/Bash run must not attach to an
existing GUI tab: unrelated conversation state invalidates review provenance.
Never attach to personal/default Chrome or use its profile or cookies. Cookie
transfer is allowed only when the current task explicitly authorizes exactly
one named agent-owned source; follow the guarded lifecycle in
`../../browser-control/SKILL.md`. Headless CDP is permitted only for an isolated,
task-owned browser process.

Every route must prove vendor authentication, a writable composer, exact visible
attachment names, a submitted prompt, and a response that echoes the requested
revision and attachment names. Do not enter credentials, bypass a login or
CAPTCHA, or treat an upload call without visible chips as success.

For strict-headless browser sessions, follow
[`browser-control`](../../browser-control/SKILL.md): prefer its bundled
Playwright Chromium with `headless=True` and a normal desktop user agent. Dot's
live-profile transport is a specific exception; follow [`dot`](../../dot/SKILL.md)
and do not generalize its installed-Chrome channel to other browser work. Vendor
upload controls are not interchangeable: use a documented unique file input
only where one exists, otherwise use the vendor's visible upload menu and a file
chooser.

## Gemini media

Use a fresh chat unless the current request explicitly names a destination for this media. Never infer a destination from history or a tab title. Verify the signed-in account, exact requested conversation when supplied, empty composer and response mode. Keep existing drafts and attachments untouched. Use normal chat for a critique.

1. Inspect the current composer. Gemini can have separate image, media and document inputs. For video, a candidate is `input-area-v2 input[type="file"][accept*="video/"]`. Verify a unique enabled match, acceptance of every file type and multi-file support when needed. Otherwise use the visible upload menu and its file chooser. Stage files inside the active Aside session when using that transport.
2. Wait until all previews finish processing. A movie chip may show only its duration. Inspect each visible composer preview, for example `input-area-v2 uploader-file-preview .file-preview-container`. Resolve its `aria-describedby` labels and hover for the visible filename tooltip. Require the expected number of chips, the exact filename set, no progress or error, the complete prompt read back from the editor and an enabled Send button. Use this evidence in the attachment check before sending. Thumbnails alone cannot verify names.
3. Record the previous turn count. Click Send once and check for a new echo and an empty composer. On a rights reminder, obtain the user's decision and check whether confirmation submitted the request. Never blindly retry. Check that the new response identifies the files it inspected. Report missing media coverage as inconclusive. Keep the conversation private.
