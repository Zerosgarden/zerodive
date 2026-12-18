#!/bin/zsh
# Packs a built app into a drag-to-install disk image.
#
#   scripts/make_dmg.sh build/<APP_NAME>.app      -> dist/<APP_NAME>-<VERSION>.dmg (+ .sha256)
set -euo pipefail
APP="${1:?usage: make_dmg.sh path/to/App.app}"
ROOT="${0:A:h:h}"
source "$ROOT/project.env"
NAME="${APP:t:r}"
OUT="$ROOT/dist/${NAME}-${VERSION}.dmg"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$ROOT/dist"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$OUT"
hdiutil create -quiet -volname "$NAME" -srcfolder "$STAGE" -fs HFS+ -format ULMO -ov "$OUT"
shasum -a 256 "$OUT" | sed "s|$ROOT/dist/||" > "$OUT.sha256"
echo "✓ $(du -h "$OUT" | cut -f1)  $OUT"
cat "$OUT.sha256"
