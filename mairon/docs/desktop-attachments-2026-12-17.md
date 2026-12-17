# Desktop chat attachments

## Problem and users

A Mairon desktop operator needs to add several local files without opening the picker, send up to the destination's announced cap, and identify and inspect images directly in the message. The desktop composer and its loopback proxy still cap at 10; the relay and orchestrator cap at 20.

## Scope and constraints

Change the desktop web UI and loopback proxy, not the iPhone build, relay, orchestrator, native recipient policy or attachment byte limit. Failed intake sends nothing and preserves the draft. A destination that supports one file or a lower cap keeps its restriction. Attachment type, order, native reply target and one logical send remain unchanged. Never persist local preview bytes or URLs.

## Interaction sketch

```
Composer: [＋] [Write a message            ] [Send]
Drop state:   [Drop files to attach             ]
At limit:     [20 thumbnails/files, unchanged  ]
               A message can contain at most 20 attachments.

Message:  Test frames
          [ image thumbnail ] [ image thumbnail ]
          Click a thumbnail → [Close] full image
```

## Design and acceptance

- Picker and drop use one intake and all-or-nothing limit check. During a file drag, mark the composer and say whether it can accept more. Nonfile drags do not add anything. Use keyboard-accessible thumbnails and a native modal with Escape and Close.
- Desktop reads the relay's `max_attachments` and existing capability flags, clamps at 20 and falls back conservatively when a destination has no verified batch cap. Check the cap again before dispatch. Proxy allows 20 and rejects 21 while preserving the aggregate 32 MiB validation.
- Thread images use existing authorized media. Local outgoing image previews stay available while the desktop session is open and degrade to filenames after reload. Clearing a draft or canceling an unsent turn releases its preview URLs. Do not log local files or share preview state across destinations.

## Test and rollout

Verify a visible drag target, 20 files picked/dropped, rejection of the 21st with draft intact, a lower-cap route's rejection, exact attachment order and full-image open/close. Check existing draft, reply, delivery, and recipient-bound media regressions. Record before and after against the desktop and relay loopback servers with an isolated destination; no live sends. Do not claim iPhone, WKWebView or provider proof from this run. Draft PR only; no release, install or merge.
