#!/bin/zsh
# Renames the product everywhere it appears (project.env, defaults, README, docs, tests).
#
#   scripts/rename.sh NewName [github-repo-slug]
#
# The bundle id becomes io.github.zerosgarden.<newname-lowercase>. Run from a clean git tree and review the diff.
set -euo pipefail
NEW="${1:?usage: rename.sh NewName [repo-slug]}"
ROOT="${0:A:h:h}"
source "$ROOT/project.env"
OLD="$APP_NAME"
SLUG="${2:-${NEW:l}}"
OLD_SLUG="${OLD:l}"
[[ "$NEW" =~ ^[A-Za-z][A-Za-z0-9]{1,30}$ ]] || { echo "name must be letters/digits, 2–31 chars"; exit 1; }
cd "$ROOT"
files=(project.env README.md docs/ARCHITECTURE.md brain/config.py app/Sources/App/Shared.swift app/Package.swift
       tests/app/harness.py tests/integration_run.py SECURITY.md)
for f in $files; do
  [[ -f "$f" ]] || continue
  sed -i '' -e "s/${OLD}/${NEW}/g" -e "s|zerosgarden\.${OLD_SLUG}|zerosgarden.${NEW:l}|g" \
            -e "s|Zerosgarden/${OLD_SLUG}|Zerosgarden/${SLUG}|g" -e "s|cd ${OLD_SLUG}$|cd ${SLUG}|g" "$f"
done
echo "✓ renamed ${OLD} -> ${NEW} (bundle id io.github.zerosgarden.${NEW:l}, repo Zerosgarden/${SLUG})"
git --no-pager diff --stat
