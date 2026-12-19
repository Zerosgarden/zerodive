#!/bin/zsh
# Embeds a self-contained Python runtime + the brain's dependencies into an app bundle.
#
#   scripts/embed_python.sh build/<APP_NAME>.app
#
# Python comes from python-build-standalone (official Astral builds), pinned by version AND SHA-256.
# Python packages are pinned in requirements.lock by version AND wheel SHA-256 (pip --require-hashes); wheels
# are downloaded once into build/wheels and additionally checked against PyPI's published digests.
set -euo pipefail

APP="${1:?usage: embed_python.sh path/to/App.app}"
ROOT="${0:A:h:h}"
PY_TAG="20261215"
PY_FILE="cpython-3.13.18+${PY_TAG}-aarch64-apple-darwin-install_only.tar.gz"
PY_SHA256="181427362c2020b901e316118aecf7f1c8960a5cba34981c597e2dde35b01793"
CACHE="${ROOT}/build/cache"
WHEELS="${ROOT}/build/wheels"
DEST="${APP}/Contents/Resources/python"

mkdir -p "$CACHE" "$WHEELS"

# 1) Python runtime (download once, verify every time)
if [[ ! -f "$CACHE/$PY_FILE" ]]; then
  echo "• downloading $PY_FILE"
  curl -fL --proto '=https' --tlsv1.2 -o "$CACHE/$PY_FILE.part" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PY_FILE//+/%2B}"
  mv "$CACHE/$PY_FILE.part" "$CACHE/$PY_FILE"
fi
echo "$PY_SHA256  $CACHE/$PY_FILE" | shasum -a 256 -c - >/dev/null || { echo "✗ Python checksum mismatch"; exit 1; }
rm -rf "$DEST"
mkdir -p "$DEST"
tar -xzf "$CACHE/$PY_FILE" -C "$DEST" --strip-components 1
PY="$DEST/bin/python3"
export PYTHONDONTWRITEBYTECODE=1     # running pip must not leave .pyc files with this machine's paths in the bundle
echo "• python: $("$PY" --version)"

# 2) Wheels (download once), then verify against PyPI digests
if [[ -z "$(ls -A "$WHEELS" 2>/dev/null)" ]]; then
  echo "• downloading wheels"
  "$PY" -m pip download --quiet --only-binary=:all: --require-hashes --dest "$WHEELS" -r "$ROOT/requirements.lock"
fi
"$PY" -I "$ROOT/scripts/verify_wheels.py" "$WHEELS"

# 3) Install offline from the verified wheels only
"$PY" -m pip install --quiet --no-index --find-links "$WHEELS" --require-hashes --no-compile -r "$ROOT/requirements.lock"

# 4) Slim down (test suites, GUI toolkits), then precompile: the app sets PYTHONDONTWRITEBYTECODE=1 so nothing is
#    ever written into the signed bundle at runtime
find "$DEST" -type d \( -name "test" -o -name "tests" -o -name "idle_test" \) -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf "$DEST/lib/python3.13/ensurepip" "$DEST/lib/python3.13/tkinter" "$DEST/lib/python3.13/idlelib"
# precompile with a neutral path inside the .pyc files (otherwise each one holds the build folder's absolute path)
find "$DEST" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
"$PY" -m compileall -q -j 0 -s "$DEST" -p "/python" "$DEST/lib" >/dev/null 2>&1 || true
# console scripts written by pip start with "#!<absolute path to python>": make them relocatable (pip's own trick)
"$PY" -I "$ROOT/scripts/relocate_scripts.py" "$DEST/bin"
echo "✓ embedded Python ready: $(du -sh "$DEST" | cut -f1)"
