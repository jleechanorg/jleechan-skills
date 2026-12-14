# Mirror supervision and status

## Problem

A task can stop after one turn while its terminal stays open. A reused pane can also point at a different checkout or run several reviewers.

## User story

When I move work between computers, I want the same agent settings and a supervisor who gives the worker its next assignment. I want to see the last thing each worker said and when it said it.

## Scope

The caller supervises the receiving worker. The transfer record identifies the writer, supervisor and destination. Instinct receives status copies. The Linux status command reads only named tmux sessions.

## Interface

Run `python3 scripts/linux_worker_status.py SESSION [SESSION ...]` in the skills checkout on Linux. Each JSON line identifies a pane and its current checkout, last assistant sentence, message and tool timestamps, current turn settings and transcript size. This terminal workflow has no graphical interface.

## Acceptance

Both launch examples carry the verified model and effort through SSH. A finished turn triggers a check of the remaining goal. The reader distinguishes the primary Codex transcript from reviewer output and reports missing sessions with a nonzero exit.

## Validation

Exercise both shell examples with an offline SSH stand-in, run synthetic transcript tests and compare two live samples with the selected panes and their primary transcripts. Check the recorded host and assignment before acting on any result.

## Limits and rollback

Sentence splitting uses punctuation. Inspect the original message for ambiguous formatting. Keep results private. Operators can inspect panes directly if the helper is unavailable. Reverting the skill changes leaves running sessions in place.
