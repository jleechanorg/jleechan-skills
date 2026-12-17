# Mairon: open named files in synced chat

## Outcome and user story

When a file arrives in an Instinct conversation, I can identify it by filename and open it from its chat tile. Markdown, plain text and ZIP files are distinguishable before any tap.

## Non-goals

Do not change the relay schema, attachment ID ownership, authorization, network limits, send path, or image and video behavior. Do not reinstall or operate physical devices as evidence. Do not automatically open or extract incoming files.

## Acceptance and mock

- A loaded file tile shows a document icon, sender filename (when available), byte count and a recognizable open affordance. A missing name has a neutral fallback.
- Tap opens an app-local native preview; closing it returns to the exact thread. No tap means no viewer launch. JPG/MP4 still follow their existing rendering path.
- Loading and retry still work; transient files remain per-instance and are cleaned up. Sender metadata cannot select an absolute/parent path or unexpected executable extension.
- Tile layout: `[document icon] notes.txt [open icon]`, with size below the filename. Existing bounded inert text snippet can appear below the tile.

## Proof and risk

Check the existing relay's emitted fields and native decoder with synthetic data. Simulate title/action for `.md`, `.txt` and `.zip` in an isolated no-network iPhone simulator; exercise a real tap into native preview and dismissal. Run core and relay regressions and inspect rendered simulator evidence. Check stale or missing metadata and safe temporary names. The risk is treating an incoming filename as an instruction or a path; it is display metadata only, with private temp files and a user tap before native preview. Unknown types retain an inert local extension.
