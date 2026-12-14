#!/bin/bash
set -euo pipefail

repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
scratch_dir="$(mktemp -d "${TMPDIR:-/tmp}/mairon-attachment-tests.XXXXXX")"
trap 'rm -rf "$scratch_dir"' EXIT

swiftc -emit-library -emit-module -module-name MaironCore \
  -emit-module-path "$scratch_dir/MaironCore.swiftmodule" \
  -o "$scratch_dir/libMaironCore.dylib" \
  "$repo_root"/mairon/Sources/MaironCore/*.swift

swiftc -module-name AttachmentComposerSyntheticTests \
  -I "$scratch_dir" -L "$scratch_dir" -lMaironCore \
  -Xlinker -rpath -Xlinker "$scratch_dir" \
  "$repo_root/mairon/Sources/Mairon/AttachmentComposer.swift" \
  "$repo_root/mairon/Tests/AttachmentComposerSyntheticTests.swift" \
  -o "$scratch_dir/AttachmentComposerSyntheticTests"

"$scratch_dir/AttachmentComposerSyntheticTests"
