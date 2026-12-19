---
name: aside-browser-default
description: Run Aside in background without stealing focus for authenticated sites, or continue its visible agent-owned session with current-thread permission; use isolated headless Chromium for CI and deterministic tests. See browser-control for isolation.
when_to_use: Browser automation, scraping, screenshots, localhost UI checks, cookie injection flows, /browser command, public-data lookups
allowed-tools: mcp__aside-mcp, aside, mcp__playwright-mcp (fallback), mcp__plugin-superpowers-chrome__chrome_use_browser (fallback)
context: hermes
---

# Aside Browser Default

## Contract

Aside's current CLI does not document a headless mode; background operation of its GUI browser is not headless. Run Aside without taking focus by default (§ Background mode), verifying the frontmost app is unchanged. When headless execution is required, use isolated headless Chromium; do not claim an Aside session is headless merely because its window is in the background.

Apply [browser-control's browser-context isolation contract](../browser-control/SKILL.md#browser-context-isolation--required-for-every-route) first. Aside is primary when it can operate in the background or the user explicitly permits its visible session in the current thread; otherwise use isolated headless Playwright Chromium. Never attach to, focus, or import cookies from the personal **desktop Chrome** browser.

**Default: Aside in background mode** for live websites and authenticated sessions, reusing whichever Aside profile is already signed in. Isolated headless Chromium is the default for CI, Linux, deterministic local-app tests, and whenever background mode is unavailable or unverified unless the user explicitly permits the visible Aside session in the current thread. No user request to show or use a browser authorizes use of a personal **desktop Chrome** window/profile.

| Tool | Role | When to use |
|------|------|-------------|
| **`aside` CLI / `aside-mcp`** | Default (background mode) | Agent-owned profile per § Background mode; continue after a focus change only with current-thread explicit user permission |
| `mcp__playwright-mcp` | Default (headless) | Headless isolated browser for CI, Linux, deterministic tests, and when Aside background mode is not verified and visible use is not authorized |
| `mcp__plugin-superpowers-chrome__chrome_use_browser` | Fallback | Only when Chrome-specific behavior is required (e.g., you need Chrome's exact `--user-data-dir` semantics for a particular test) |

Keep Chromium headless by default. A current-thread explicit request or permission to continue in a visible Aside session permits its existing agent-owned profile for that task; do not steal focus or activate unrelated apps. Never use a personal **desktop Chrome** profile. Otherwise, verify background operation (frontmost app unchanged) or use isolated headless Chromium.

## Background mode

The installed Aside CLI currently documents no headless flag. Background mode is a no-focus-steal GUI workflow on macOS, not headless execution.

1. **Every Aside profile is agent-owned — reuse the signed-in ones directly.** Aside is the agent
   automation browser, deliberately separate from the user's desktop Chrome, so its connected profiles
   (`u0`-`u3`, including ones signed into a personal service account) are usable for authenticated tasks
   as-is. Do not reject a profile because of its account identity or its open tabs, and do not sign out or
   re-login to "make it agent-owned". Drive it with `aside repl --account <id>` (or `aside-mcp`) and reuse
   the existing signed-in session.
   - **Launch without taking focus.** Never use `open -a`, `open -g -a`, or `open <url>`: those take focus
     and a cold start can restore windows. Start from the app binary:
     `/Applications/Aside.app/Contents/MacOS/Aside --profile-directory="<profile dir>" --no-startup-window &`
     Profile directories are in `~/Library/Application Support/Aside/Local State` (`profile.info_cache`).
   - This skill governs Aside only. **Desktop Chrome's profiles and cookies remain off-limits** under
     browser-control's isolation contract; an Aside profile is never a licence to touch Chrome.
2. **Drive tabs only through** `aside repl --account <agent-account>` or `aside-mcp` (`openTab`, `snapshot`, `closeTab`).
3. **Verify no focus was stolen:** record the frontmost app
   (`osascript -e 'tell application "System Events" to get name of first process whose frontmost is true'`)
   before starting Aside and again after the first action. Unchanged → background mode is proven;
   continue. Changed → background mode is unverified: unless the user explicitly permits continuing
   visibly in the current thread, use isolated headless Chromium (or browser-control's one-line
   blocker on a fingerprint-sensitive site), reporting both app names. With that permission, continue
   in the agent-owned Aside profile without claiming it is headless; do not move focus again. A transport
   failure is the same availability fallback, not a permission denial —
   report the layer per § Phase 1.5.

## Why Aside

Aside is a Y Combinator–backed AI-native Chromium browser launched June 2026. Advantages over the prior default:

- **AI-native design** — Aside's `aside "..."` NL agent and `--effort ultrabrowse` mode can plan + execute multi-step browser workflows without the agent writing Playwright scripts.
- **Same Chrome internals** — Aside is Chromium-based, so `document.querySelector`, CDP, computed styles, etc. all work identically.
- **Persistent browser session** — Aside runs as a long-lived daemon (`~/Library/Application Support/Aside/AsideDaemon/...`); opening 100 tabs across 100 agent calls doesn't spawn 100 browser processes.
- **MCP server first-class** — `aside mcp` exposes the browser over the standard MCP protocol, so any agent runtime that supports MCP (Claude Code, Codex, Cursor, AO) can use it as a drop-in browser tool.

## Phases

### Phase 1 — Before any browser action

1. **Start or reuse Aside in background mode** (§ Background mode) on any signed-in Aside profile. Metadata or account-list output alone does not prove a connected profile; check `aside host profiles --account <id>`.
2. **Inspect only tabs relevant to the task.** Do not read, print, or interact with unrelated personal tabs. If the CLI/MCP transport itself fails, use isolated headless Chromium.
3. **For complex multi-step work** (scraping, public-data lookups, forms), prefer `aside "..."` NL agent with `--effort ultrabrowse`.
4. **For deterministic scripted work** (screenshot a URL, click a button, fill a form), prefer `aside repl "..."` with the Playwright-shaped API (`openTab`, `snapshot`, `listBrowserTabs`).
5. **For agent-runtime MCP tool exposure**, use `mcp__aside-mcp__*` (`browser_profiles` -> `repl`) if the runtime exposes it; otherwise drop to `aside repl` from a terminal tool call. If `/browser` invokes a Chrome-only `browser` subagent that fails with `Could not find DevToolsActivePort`, drive `aside-mcp` directly instead of treating Chrome DevTools as a hard blocker.
6. **Otherwise use** `mcp__playwright-mcp` (headless Chromium) in an isolated context.

### Authentication and API boundary

Do not turn a browser login, consent, or MFA failure into a direct request to an internal API using browser cookies, copied headers, or bearer tokens. Do not mine HARs or browser storage for credentials. Use a provider-owned API/OAuth flow when the task authorizes it. The one permitted local cookie-transfer exception is a task that explicitly authorizes transfer from exactly one named agent-owned profile; follow browser-control's guarded lifecycle and stop on login, consent, or MFA. This does not authorize direct API probing.

### Phase 1.5 — Failure classification

Before saying "Aside is broken", classify which layer is actually failing:

1. **Transport healthy, browser workflow healthy**
   - CLI/MCP calls succeed
   - tab listing / openTab / attach work
2. **Transport healthy, fresh-tab workflow unhealthy**
   - CLI/MCP calls succeed
   - existing tabs may still be readable or attachable
   - a specific `openTab()` or profile bridge may fail
3. **Transport healthy, auth/UI blocking**
   - page loads, but the site is at login, consent, or chooser state
   - try one-click continuations, and on pre-filled email screens (e.g., Apple ID / App Store Connect in Aside) click `Continue` and submit Aside's autofilled `Sign In` once before declaring a hard blocker; stop if `Continue` reveals an empty password field, Passkey, or CAPTCHA, or if submitting `Sign In` produces rejected credentials, CAPTCHA, Passkey, or a 2FA challenge
4. **Transport unhealthy**
   - CLI/MCP init itself fails
5. **Runtime split-brain**
   - standalone `aside` CLI may fail while the agent's built-in Aside browser tool still works
   - or the reverse: the tool session may be stale while a fresh CLI/MCP session is healthy

Always report which layer failed. Do not collapse these into one generic "Aside failed" diagnosis.
Do not assume a failing standalone CLI means the browser tool is dead, or that a stale browser tool session means all Aside entrypoints are dead.

### Phase 2 — During automation

- **REPL pattern** (works in both `aside repl` and `aside mcp`) — see `references/aside-repl-api-gotchas.md` for the full verified surface; the most common pitfall is that `screenshot()` doesn't exist (use `annotatedScreenshot()`), `fs`/`require`/`process` are not in the REPL sandbox, and `listBrowserTabs()` is a Promise whose entries use plain properties (not methods):
  ```js
  const p = await openTab('https://example.com');
  const s = await snapshot(p, { interactive: true });
  console.log(s.tree);     // or s.title, s.url, s.childCount
  await closeTab(p);       // close only this task-owned tab
  ```
- **NL agent pattern** (best for "find X on this site" tasks):
  ```bash
  aside --account <agent-account> --effort ultrabrowse "Find the next available AirBnB near 1127 Riverside Drive that sleeps 4 and has AC, return the listing URL + price + availability dates"
  ```
- **Live tab list pattern** (when an Aside tab is already open):
  ```js
  // ⚠️ listBrowserTabs() is a Promise; entries are plain-property objects
  const tabs = await listBrowserTabs();
  tabs.forEach(t => console.log(t.url, '|', t.title));
  ```
- **Screenshot-to-disk pattern** (REPL has no `fs`/`require`/`process` — emit base64 to stdout, decode in caller):
  ```js
  const p = await openTab('https://example.com');
  await new Promise(r => setTimeout(r, 4500));
  const shot = await annotatedScreenshot(p);   // NOT screenshot() — that doesn't exist
  console.log('B64:' + shot.base64Image);
  ```
- **OAuth:** use only the provider's supported OAuth flow in an already authorized, isolated browser context. Do not intercept a system opener, log authorization URLs, launch or drive a personal desktop browser (Aside in background mode on an agent-owned profile is allowed), clear cached tokens, or reuse personal browser state. The legacy recipe at `references/oauth-capture-and-drive.md` is retired and non-executable.
- **Session continuity** (continue a prior NL session):
  ```bash
  aside --session <id> "Continue from where we left off"
  ```
- **Account switching** (rare; for multi-account flows):
  ```bash
  aside --account <agent-owned-account-id> "open https://example.com"
  ```

### Phase 3 — After session

- Close only the exact tabs opened by this task when they are no longer useful. Never call `closeAllTabs()` on a shared browser.
- Keep Chromium headless by default. If the current thread explicitly permits the visible Aside session, the existing agent-owned Aside profile may be used. A visible Chromium fallback still requires a separate task-owned browser process/profile/context; never use a personal **desktop Chrome** profile.

## Aside is not running

Start it in background mode (§ Background mode). If the app is not installed, background start fails, or the frontmost app changes without the user's explicit current-thread permission to continue visibly, use isolated headless Chromium. Never use plain `open -a Aside`, `open <url>`, or anything that activates the app.

If the Aside CLI or app is not installed, use isolated headless Chromium; installing or repairing Aside is outside this skill's browser-task path.

## Additional rules from the 2026-07-11 social-staging run

- A visible compose form is not proof the draft is staged. Read the field back or otherwise verify the text persisted.
- Login walls, chooser screens, and consent prompts are access boundaries. Continue only through the provider-supported flow in the already authorized isolated context; do not bypass them, request credential entry, or treat cookie transfer as recovery from these controls.
- Prefer current live browser evidence over stale session logs, old failure notes, or previous daemon incidents.
- If the source content came from a LinkedIn post that links outward, extract and propagate the canonical outbound URL instead of reposting the LinkedIn shortlink.
- If media is central to the post, carry the exact asset path through the workflow so the agent knows what to upload.

## Anti-patterns (BANNED)

- ❌ Falling back to a personal browser when the isolated headless route is unavailable
- ❌ Declaring a platform "staged" from a screenshot of an empty compose box or login wall
- ❌ Treating a broken `openTab()` path as proof that all existing Aside tabs are unusable
- ❌ Reporting generic "Aside broken" status without separating transport, browser-bridge, and auth-state failures
- ❌ Calling `show_browser` by default or launching headed mode as an ordinary fallback; the headless-only default applies to Playwright/browserclaw fallback routes. Current-thread explicit permission may allow the existing agent-owned Aside session; a visible Chromium fallback requires a separate verified task-owned profile.
- ❌ Using `mcp__claude-in-chrome__*` for any browser work (requires extension, fails headless/CI)
- ❌ Copying cookies between browsers. The only permitted exception is the explicitly authorized, one-agent-owned-source transfer in browser-control; it must use the guarded private-temp lifecycle and must not bypass an access control.
- ❌ Assuming Aside CLI can read Chrome/Comet/Arc history (separate cookie stores)
- ❌ Calling `screenshot()` in the REPL — it doesn't exist; use `annotatedScreenshot()` which returns `{base64Image: "..."}`. See `references/aside-repl-api-gotchas.md`.
- ❌ Using `listBrowserTabs()` synchronously — it's a Promise; entries are `{url, title}` plain-property objects, not callables. See `references/aside-repl-api-gotchas.md`.
- ❌ Using `require('fs')` or `process.stdout` inside the REPL — only `Buffer` and the Aside functions are in scope. Save files by emitting base64 to stdout and decoding in the caller.

## Path / tool availability matrix (macOS defaults; verify at run time)

| Component | Path / URL | Verified? |
|---|---|---|
| Aside GUI app | `/Applications/Aside.app` | ✅ |
| Aside CLI binary | `command -v aside` (stop with "aside not installed" if absent) | verify at run time |
| Aside CLI version | `aside --version` | verify at run time |
| Aside daemon | `~/Library/Application Support/Aside/AsideDaemon/<arch>/<version>/Aside Daemon.app` | verify at run time |
| Aside account | `* u0 '<account-email>'` Google provider, `Profile 0` | ✅ |
| Aside MCP (HTTP) | `http://127.0.0.1:8013/mcp` | ✅ (in `~/.claude/mcp-strict.json` + `~/.claude.json`) |
| Aside MCP (stdio) | `aside mcp` | ✅ |
| Aside Safe Storage keychain | `Aside Safe Storage` / `Aside` | ✅ |
| Aside cookie DB | `~/Library/Application Support/Aside/Default/Cookies` | ✅ |

## Cross-browser cookie portability

Aside and Chrome use separate macOS Keychain entries. This is portability background, not permission to copy cookies. Any transfer is limited to the exact, explicitly authorized agent-owned source and guarded private-temp lifecycle in browser-control; personal Chrome is never a source. Re-encryption does not authorize bypassing an access control.

## Verification

```bash
# 1. CLI alive
aside --version       # prints the installed version
aside account list    # * u0  '<account-email>'  signed in
aside host profiles --account <agent-account>   # agent profile must show connected

# 2. REPL alive
aside repl --account <agent-account> "console.log('ok')"        # [ok | <Nms>]
  aside repl --account <agent-account> "(async () => console.log((await listBrowserTabs()).length))()" # number of open tabs

# 3. NL agent alive
aside --account <agent-account> "Open https://example.com and report the title"  # returns "Example Domain"

# 4. MCP server reachable
curl -fsS http://127.0.0.1:8013/mcp -X POST -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | head -5
```

## Output format

When reporting browser work, include `browser_mode: aside-cli` (or `aside-mcp` / `playwright-fallback` / `superpowers-chrome-fallback`) in the status line.

## Administrative rollback

A machine-local rollback script (for example one under `${HERMES_HOME:-$HOME/.hermes}/scripts/`, if present) changes user-wide agent configuration and resets the macOS default browser. It is not a browser-recovery fallback and must not be run during ordinary browser work. Any configuration migration requires a separate, explicitly scoped task.

## References

- `references/aside-repl-api-gotchas.md` — verified REPL API surface (2026-07-05): `screenshot()` doesn't exist, `fs`/`require`/`process` not available, `listBrowserTabs()` is a Promise, `openTab()` returns CDP target object. Must-read before writing any `aside repl` automation.
- `references/oauth-capture-and-drive.md` — retired OAuth recipe notice. Do not execute the former opener-shadowing, desktop-browser, or direct API-probe flow.
- If `WIKI_ROOT` is set, related notes may exist under `$WIKI_ROOT/wiki/` (for example an `AsideBrowser` entity page); skip when unset.
- Dot messaging: [dot](../dot/SKILL.md#where-to-talk-to-dots) — configured Aside profiles (one independent profile per Dot account; verify `aside account list`, connected profile binding via `aside host profiles --account <id>`, and seat identity/composer health before declaring a seat unreachable) are the preferred multi-account route when shared-cookie box browsers drop sessions.
- Aside docs: <https://docs.aside.com/help/developers>
