# X engagement-bait mute guide

Use this reference to reduce engagement bait on X, review a mute list, or find
saved posts that may match it. Treat phrases as candidates, not proof of spam.
Read the current X help and available X/browser tool instructions; use the
signed-in account selected for the task and verify it before making changes.

## Select phrases

1. Inspect the existing muted words and the user's requested scope. Preserve
   existing settings and explicitly excluded phrases. Do not add, remove, or
   install anything merely because it appears in a public list.
2. Start with the examples below or review existing public lists, such as
   [defluff's social-media pack](https://github.com/ahmedak/defluff/blob/main/src/defluff/data/packs/social-media.txt)
   and the `BAIT` list in [Slop Filter for X](https://github.com/midego1/slop-filter-for-x/blob/main/src/detector.js).
   These are sources of suggestions, not authoritative spam classifications.
   Review upstream licensing before copying material. Both include
   `bookmark this`; do not include it if the user excluded it.
3. Consider spelling and punctuation variants separately, including censored
   spellings. Do not assume an asterisk is a wildcard. Prefer specific phrases;
   broader phrases can hide useful posts. Only apply the phrases the user
   authorized, with the requested duration, timeline and notification scope.

### Saved phrase list

```text
holy fck
holy fuck
holy f*ck
im begging you
i'm begging you
i am begging you
this changes everything
the game has changed
you're not ready for this
this is insane
how is this even possible
i can't believe this is free
nobody is talking about this
stop scrolling
let that sink in
wait for it
repost to spread the word
ai just killed
you are using ai wrong
most people don't know
here are 10 prompts
save this for later
```

Recorded settings checked December 12, 2026: Home timeline and notifications, from anyone, until manually unmuted. `bookmark this` is an explicit exception and is not muted. This is a record, not an automatic sync; confirm current X settings before restoring or changing them. The list is also a starting point, not a blanket recommendation to mute every item.

## Check bookmarks before setup

When asked to set up the starter list, treat it as the proposed blocklist,
excluding any phrases the user explicitly rejected. Before changing settings,
collect available bookmarks and check the proposed phrases as described below.
Group confirmed matches by phrase and show the user links and short excerpts.
Ask which matching phrases to mute anyway, keep unmuted, or revise. Keep
confirmed matching phrases unmuted until the user decides. If bookmark coverage
is incomplete, report the limitation: unchecked content is not evidence of no
conflicts. Ask before applying phrases whose conflict status is uncertain.
Apply phrases with no detected conflicts while awaiting a decision only within
the user’s authorized scope and if partial application is authorized.

## Apply and verify

Use X's native muted-word settings first. Add phrases individually if that is
what the current interface supports; set the requested Home timeline,
notification audience, and duration options for each. If the user has not
specified settings, state the chosen defaults before applying them. Verify the
saved list and any relevant per-phrase settings. Do not install an extension,
block accounts, or change other settings unless specifically requested.
If a save fails or its result is ambiguous, inspect the saved state before a
retry. Report exactly what was saved, excluded, or could not be verified.

## Check bookmarks

Before setup, or when asked about saved posts, collect the available bookmark list and search the
chosen muted phrases case-insensitively. Do not assume API snippets contain the
full text of long posts or quoted posts. Use X's bookmark search and open
candidate posts or articles to check their complete available text. Check
pagination and report any inaccessible, truncated, unindexed, or unsearched
content rather than claiming exhaustive coverage. An article-body match is a
possible filter match unless the actual Home behavior is verified. Link to
matching saved posts and quote only the relevant phrases. Searching is read-only:
never delete a bookmark or change a mute as part of the check unless requested.

