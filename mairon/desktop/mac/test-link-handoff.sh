#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$(mktemp -d "${TMPDIR:-/tmp}/link-handoff.XXXXXX")"
trap 'rm -rf "$OUT"' EXIT
swiftc -parse-as-library -o "$OUT/test" "$DIR/LinkHandoff.swift" "$DIR/LinkHandoffTests.swift"
"$OUT/test"
