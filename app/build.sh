#!/usr/bin/env bash
# Build "Connect Anything.app" (macOS) into ~/Applications, so it opens from
# Launchpad, Spotlight or the Dock like any app. The app runs this project's
# bridge in place: keep the project folder where it is (or rebuild after moving).
#
#   app/build.sh            build (or rebuild) the app
#   app/build.sh --open     build, then open it
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$PWD"
NAME="Connect Anything"
DEST="${CONNECT_ANYTHING_APP_DIR:-$HOME/Applications}/$NAME.app"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$DEST/Contents/MacOS" "$DEST/Contents/Resources"

xcrun clang -fobjc-arc -O2 -mmacosx-version-min=12.0 -arch arm64 -arch x86_64 \
  -framework Cocoa -framework WebKit app/main.m -o "$DEST/Contents/MacOS/ConnectAnything"

# Icon: render the SVG with Chrome if it's installed, else keep the default.
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [[ -x "$CHROME" ]]; then
  "$CHROME" --headless=new --hide-scrollbars --force-device-scale-factor=1 \
    --default-background-color=00000000 --window-size=1024,1024 \
    --screenshot="$WORK/icon.png" "file://$REPO/app/icon.svg" >/dev/null 2>&1 || true
fi
if [[ -s "$WORK/icon.png" ]]; then
  SET="$WORK/AppIcon.iconset"; mkdir -p "$SET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$WORK/icon.png" --out "$SET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s * 2)) $((s * 2)) "$WORK/icon.png" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$SET" -o "$DEST/Contents/Resources/AppIcon.icns"
fi

cat > "$DEST/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleIdentifier</key><string>local.connectanything.bridge</string>
  <key>CFBundleExecutable</key><string>ConnectAnything</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSBluetoothAlwaysUsageDescription</key>
  <string>Connect Anything uses Bluetooth to act as a controller for your Nintendo Switch.</string>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Connect Anything talks to the controller page on your phone over your Wi-Fi.</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>RepoPath</key><string>$REPO</string>
</dict></plist>
EOF

codesign --force --sign - "$DEST" >/dev/null 2>&1 || true   # ad-hoc: lets it run locally
touch "$DEST"   # refresh Finder's icon cache
echo "Built $DEST"
[[ "${1:-}" == --open ]] && open "$DEST"
exit 0
