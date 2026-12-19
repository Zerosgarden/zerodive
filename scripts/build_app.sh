#!/bin/bash
# Assembles build/<APP_NAME>.app: release build of both executables, Info.plist from project.env, the brain
# package, optionally the embedded Python runtime (EMBED_PYTHON=1 -> scripts/embed_python.sh, needs network the
# first time), then an ad-hoc code signature (inside out). Notarization needs an Apple Developer ID (see README).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/project.env"
cd "$ROOT/app"
swift build -c release
BIN="$(swift build -c release --show-bin-path)"

APP="$ROOT/build/$APP_NAME.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN/App" "$APP/Contents/MacOS/$APP_NAME"
cp "$BIN/Ear" "$APP/Contents/MacOS/${APP_NAME}Ear"
# Remove the debug map: it lists every source/object file with its absolute path on the build machine
strip -S "$APP/Contents/MacOS/$APP_NAME" "$APP/Contents/MacOS/${APP_NAME}Ear"

# The brain (Python package) – sources only
mkdir -p "$APP/Contents/Resources/brain"
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' --exclude 'tests' "$ROOT/brain/" "$APP/Contents/Resources/brain/"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>${APP_NAME}</string>
  <key>CFBundleDisplayName</key><string>${APP_NAME}</string>
  <key>CFBundleIdentifier</key><string>${BUNDLE_ID}</string>
  <key>CFBundleExecutable</key><string>${APP_NAME}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>${APP_NAME} listens when you talk to it. Speech is recognized on your Mac.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>${APP_NAME} turns what you say into text on your Mac.</string>
  <key>NSAppleEventsUsageDescription</key><string>${APP_NAME} controls apps you ask it to (for example play/pause in Spotify or the volume).</string>
</dict>
</plist>
PLIST
printf 'APPL????' > "$APP/Contents/PkgInfo"

# ---- Embedded Python runtime (TODO hook, owned by scripts/embed_python.sh) ----
if [[ "${EMBED_PYTHON:-0}" == "1" ]]; then
  "$ROOT/scripts/embed_python.sh" "$APP"
else
  echo "• no embedded Python (set EMBED_PYTHON=1 to embed it) – the app will only start a brain via APP_BRAIN_CMD"
fi

# ---- Ad-hoc signature, inside out (nested code first, the bundle last). Any signing error stops the build. ----
if [[ -d "$APP/Contents/Resources/python" ]]; then
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q "Mach-O"; then
      codesign --force --sign - --timestamp=none "$f"
    fi
  done < <(find "$APP/Contents/Resources/python" -type f \( -name '*.dylib' -o -name '*.so' -o -perm -111 \) -print0)
fi
# Privacy guard: nothing in the bundle may contain the build folder or the builder's home folder
leak="$(grep -r -l -a -F -e "$ROOT" -e "$HOME" "$APP" 2>/dev/null | head -5 || true)"
if [[ -n "$leak" ]]; then
  echo "✗ the bundle contains a path of this machine (build folder or home folder) – not shipping it:" >&2
  echo "$leak" >&2
  exit 1
fi
codesign --force --sign - --timestamp=none "$APP/Contents/MacOS/${APP_NAME}Ear"
codesign --force --sign - --timestamp=none --identifier "$BUNDLE_ID" "$APP"
codesign --verify --strict "$APP" && echo "✓ $APP ($(du -sh "$APP" | cut -f1)), ad-hoc signed"
