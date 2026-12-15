# Mairon opens to Chat

## Outcome
Put Chat first and select it when the Mac window or iOS workspace opens.

## Non-goals
No changes to chat links, delivery, settings, saved drafts, or Queue behavior.

## Acceptance
Chat appears first, followed by Queue, Cards, and History. Chat opens on a fresh launch; the other tabs remain selectable in the same relative order.

## User story
When I open Mairon, I can start a conversation without switching tabs.

## Proof plan
Check launch, tab order, navigation, and relaunch with synthetic data on Mac and an isolated iOS simulator. Use intercepted services for the desktop browser test.

## Mock
Chat (selected), Queue, Cards, History.

## Risk
Tests that expected Queue at startup must open it explicitly rather than depend on the default.
