# Mairon on localhost and macOS

The browser and the Mac window use the same built React application. The workspace
uses React Native Web for its shared layout and metric components, native HTML for
file inputs, media playback and desktop controls, and a Swift AppKit shell with
WKWebView on macOS. The SwiftUI client remains separate.

## Start

Use the [paired Mac bridge and Linux supervisor](../README.md). The local server
reads the existing chat token from `~/.local/share/mairon/chat/bearer`.
In `~/.local/share/mairon/desktop/`, put the Linux HTTPS origin including its
port in `work-origin` and its own token in `work-bearer`. Keep these files
owner-only (0600) in a private directory (0700). No tokens belong in the web bundle.

With Node 22 and Python 3.9 or later, run in this directory:

```sh
npm ci
npm run build
npm start
```

Open [Mairon](http://127.0.0.1:18799/). For the Mac bundle, use
`bash mac/build.sh` then `open build/Mairon.app`. The app uses an existing
listener only after checking a fresh challenge against its local credential.
When the port is free the wrapper starts its bundled helper. A different
listener produces an error. The bundle is signed for local development only.

## Operation

Queue shows active work and decisions, Catch up tracks updates, Cards holds
revision-specific review evidence, and History shows prior work and decisions.
Chat keeps separate drafts and transcripts per recipient. Locally queued
messages can be canceled. Confirm Send now when a destination comes back.
An uncertain message is checked by ID without being sent again. A selected
file stays in memory until sent or removed. Reattach it if the page reloads.
The browser and WKWebView have separate local storage.
Browser shortcuts in the Chat header hand HTTPS bookmarks to the system outside Mairon (a handed-off link may open an associated app, and Mairon cannot tell whether it loaded; bundled-app open behavior is not yet verified);
they do not select a chat recipient, send messages, or sync between stores.

## Shared code

Chat and Queue screens are built from React Native Web `View`, `Text` and
`Pressable` components. `src/model.ts` (review cards and decisions) and
`src/chatState.ts` (turn states and merge rules) are plain TypeScript with no
component code, so they are not moved into components. `chatState.ts` uses browser `localStorage` for drafts and history; a native
client would reuse both modules by supplying its own storage. Browser shortcut
bookmarks use a separate `localStorage` key through `webShortcuts.ts`. The earlier plan to move this state
into React Native Web components is dropped because components cannot own state
that another client must share.

A repository entry in `repositories.json` may add `"rules":{"requiredChecks":["name"]}`.
Each review card then lists, as evidence, whether that check passed, failed,
is pending or is missing at the card's exact head. It does not block a decision. Work, evidence and review
decisions use the shared services.

The service binds to IPv4 loopback and checks the Host and Origin of incoming
requests. Use a trusted single-user Mac. Local processes running as that user
can invoke the same operations. Only grant access to hosts and repositories
that this account may control.

## Check

Run `npm test` and `npm run build`. From the repository root run
`python3 -m pytest -q mairon/desktop/test_server.py`. For the optional browser
scenario, use an environment with Python Playwright and Chrome, start the
server, then run `python3 tests/browser_chat.py` from this directory.
Its isolated browser intercepts API requests with synthetic recipients and files.
