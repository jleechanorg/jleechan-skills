#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
MAIRON_DIR="$(cd "$DESKTOP_DIR/.." && pwd)"
APP="$DESKTOP_DIR/build/Mairon.app"
CONTENTS="$APP/Contents"
RESOURCES="$CONTENTS/Resources"
SERVER="$DESKTOP_DIR/server.py"
TRACE="$(cd "$MAIRON_DIR/.." && pwd)/scripts/mairon_send_trace.py"
DIST="$DESKTOP_DIR/dist"
PORTRAIT="$MAIRON_DIR/Assets.xcassets/AppIcon.appiconset/Icon.png"

for required in "$SERVER" "$TRACE" "$DIST" "$PORTRAIT" "$SCRIPT_DIR/Mairon.swift"; do
  if [[ ! -e "$required" ]]; then
    echo "Missing required desktop bundle input: $required" >&2
    exit 1
  fi
done

command -v swiftc >/dev/null || { echo "swiftc is required" >&2; exit 1; }
command -v sips >/dev/null || { echo "sips is required" >&2; exit 1; }
command -v iconutil >/dev/null || { echo "iconutil is required" >&2; exit 1; }
command -v codesign >/dev/null || { echo "codesign is required" >&2; exit 1; }

rm -rf "$APP"
mkdir -p "$CONTENTS/MacOS" "$RESOURCES"
cp "$SERVER" "$RESOURCES/server.py"
cp "$TRACE" "$RESOURCES/mairon_send_trace.py"
cp -R "$DIST" "$RESOURCES/dist"

ICON_WORK="$(mktemp -d "${TMPDIR:-/tmp}/mairon-icon.XXXXXX")"
trap 'rm -rf "$ICON_WORK"' EXIT
ICONSET="$ICON_WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for size in 16 32 64 128 256 512 1024; do
  sips -s format png -z "$size" "$size" "$PORTRAIT" --out "$ICON_WORK/icon-$size.png" >/dev/null
done
cp "$ICON_WORK/icon-16.png" "$ICONSET/icon_16x16.png"
cp "$ICON_WORK/icon-32.png" "$ICONSET/icon_16x16@2x.png"
cp "$ICON_WORK/icon-32.png" "$ICONSET/icon_32x32.png"
cp "$ICON_WORK/icon-64.png" "$ICONSET/icon_32x32@2x.png"
cp "$ICON_WORK/icon-128.png" "$ICONSET/icon_128x128.png"
cp "$ICON_WORK/icon-256.png" "$ICONSET/icon_128x128@2x.png"
cp "$ICON_WORK/icon-256.png" "$ICONSET/icon_256x256.png"
cp "$ICON_WORK/icon-512.png" "$ICONSET/icon_256x256@2x.png"
cp "$ICON_WORK/icon-512.png" "$ICONSET/icon_512x512.png"
cp "$ICON_WORK/icon-1024.png" "$ICONSET/icon_512x512@2x.png"
iconutil -c icns "$ICONSET" -o "$RESOURCES/AppIcon.icns"

BUILD_NUMBER="${MAIRON_BUILD_NUMBER:-2}"
cat > "$CONTENTS/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>CFBundleExecutable</key><string>Mairon</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleIdentifier</key><string>org.mairon.desktop</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>Mairon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>${BUILD_NUMBER}</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key><false/>
    <key>NSExceptionDomains</key>
    <dict>
      <key>127.0.0.1</key>
      <dict>
        <key>NSExceptionAllowsInsecureHTTPLoads</key><true/>
        <key>NSIncludesSubdomains</key><false/>
      </dict>
    </dict>
  </dict>
</dict>
</plist>
PLIST

SWIFT_TARGET="${MAIRON_SWIFT_TARGET:-$(uname -m)-apple-macosx13.0}"
swiftc -O -parse-as-library -target "$SWIFT_TARGET" \
  -framework AppKit -framework UniformTypeIdentifiers -framework WebKit \
  -o "$CONTENTS/MacOS/Mairon" "$SCRIPT_DIR/Mairon.swift" "$SCRIPT_DIR/LinkHandoff.swift"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

echo "Built $APP"
