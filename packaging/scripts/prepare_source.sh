#!/usr/bin/env bash
# Stage the app's source in build/src for PyInstaller.
# Prefers the `app/` package; falls back to the single-file prototype
# (repo root, or extracted from files.zip).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="$ROOT/build/src"
rm -rf "$DEST" && mkdir -p "$DEST"
MOD=Smart_University_Resource_Optimizer.py
if [ -f "$ROOT/app/__main__.py" ]; then
  cp -R "$ROOT/app" "$DEST/app"
  find "$DEST" -name __pycache__ -prune -exec rm -rf {} +
elif [ -f "$ROOT/$MOD" ]; then
  cp "$ROOT/$MOD" "$DEST/"
elif [ -f "$ROOT/files.zip" ]; then
  unzip -o -q -j "$ROOT/files.zip" "$MOD" -d "$DEST"
else
  echo "Cannot find app/, $MOD or files.zip" >&2; exit 1
fi
echo "Source staged in $DEST:"; ls "$DEST"
