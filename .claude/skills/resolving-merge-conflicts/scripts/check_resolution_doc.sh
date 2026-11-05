#!/usr/bin/env bash
# Fail unless every file that conflicted in a merge commit in BASE..HEAD has a
# heading (path in backticks) in a resolution doc under DOC_DIR that was added
# or changed in the same range. Conflicts are recomputed with `git merge-tree`, so rerere or a
# hand-resolved index cannot hide them.
# Usage: check_resolution_doc.sh [BASE] [DOC_DIR]
#   BASE defaults to the branch upstream, else origin/main; DOC_DIR to docs/conflicts.
set -euo pipefail

base="${1:-$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null || echo origin/main)}"
doc_dir="${2:-docs/conflicts}"
conflicted=$(mktemp)
trap 'rm -f "$conflicted"' EXIT

for merge in $(git rev-list --merges "$base..HEAD"); do
    read -r -a parents <<<"$(git rev-list --parents -n 1 "$merge" | cut -d' ' -f2-)"
    if [ "${#parents[@]}" -ne 2 ]; then
        echo "FAIL: $merge is an octopus merge; resolve and document pairwise" >&2
        exit 1
    fi
    status=0
    out=$(git merge-tree --write-tree --name-only --no-messages \
        "${parents[0]}" "${parents[1]}") || status=$?
    if [ "$status" -gt 1 ]; then
        echo "FAIL: git merge-tree errored on $merge" >&2
        exit 1
    fi
    [ "$status" -eq 1 ] && printf '%s\n' "$out" | tail -n +2 | sed '/^$/d' >>"$conflicted"
done

if [ ! -s "$conflicted" ]; then
    echo "OK: no conflicted merges in $base..HEAD"
    exit 0
fi

docs=$(git diff --name-only --diff-filter=AM "$base...HEAD" -- "$doc_dir" | grep '\.md$' || true)
if [ -z "$docs" ]; then
    echo "FAIL: conflicts resolved in $base..HEAD but no resolution doc under $doc_dir/ in this push. Conflicted files:" >&2
    sort -u "$conflicted" | sed 's/^/  /' >&2
    exit 1
fi

body=$(for d in $docs; do git show "HEAD:$d"; done)
fail=0
# Read each check to completion. grep -q under pipefail closes the pipe early
# and a SIGPIPE is reported as a miss even when the text is present.
while read -r f; do
    if ! printf '%s\n' "$body" | grep -E '^#+ ' | grep -F -- "\`$f\`" >/dev/null; then
        echo "FAIL: conflicted file has no heading in the resolution doc: $f" >&2
        fail=1
    fi
done < <(sort -u "$conflicted")
for marker in 'Kept both|Combined|Dropped side' '^- Before:' '^- After:'; do
    if ! printf '%s\n' "$body" | grep -E -- "$marker" >/dev/null; then
        echo "FAIL: resolution doc missing required element: $marker" >&2
        fail=1
    fi
done
[ "$fail" -eq 0 ] && echo "OK: $(sort -u "$conflicted" | wc -l | tr -d ' ') conflicted file(s) documented in: $docs"
exit "$fail"
