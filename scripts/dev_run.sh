#!/bin/bash
# Development run: builds both Swift executables into build/ and starts the app with the brain from the source tree,
# so Python changes need no rebuild.
#   scripts/dev_run.sh [app flags]        e.g. --no-onboarding, --preview, --hub-preview, --settings-preview
# Environment: PYTHON (interpreter with requirements.lock installed; default .venv/bin/python, else python3),
#              APP_BRAIN_CMD (full brain command, overrides PYTHON), CONFIG=release for an optimized build.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/project.env"
CONFIG="${CONFIG:-debug}"
cd "$ROOT/app"
swift build -c "$CONFIG"
BIN="$(swift build -c "$CONFIG" --show-bin-path)"
mkdir -p "$ROOT/build"
cp "$BIN/App" "$ROOT/build/$APP_NAME"
cp "$BIN/Ear" "$ROOT/build/${APP_NAME}Ear"

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x "$ROOT/.venv/bin/python" ]]; then PYTHON="$ROOT/.venv/bin/python"; else PYTHON="$(command -v python3)"; fi
fi
export APP_NAME
export APP_BUNDLE_ID="$BUNDLE_ID"
export APP_EAR="$ROOT/build/${APP_NAME}Ear"
export APP_BRAIN_CMD="${APP_BRAIN_CMD:-\"$PYTHON\" -B -m brain}"
export APP_BRAIN_CWD="$ROOT"
echo "• app:   $ROOT/build/$APP_NAME"
echo "• brain: $APP_BRAIN_CMD (cwd $ROOT)"
echo "• logs:  ~/Library/Logs/$APP_NAME/"
exec "$ROOT/build/$APP_NAME" "$@"
