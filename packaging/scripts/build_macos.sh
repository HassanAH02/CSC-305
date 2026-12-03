#!/usr/bin/env bash
# Build the macOS app bundle and a drag-to-Applications .dmg in dist/release/.
# The app is unsigned: first launch needs right-click > Open (or System Settings > Privacy & Security > Open Anyway).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
VERSION="${APP_VERSION:-1.0.0}"
ARCH="$(uname -m)"
PY="${PYTHON:-python3}"
APP="Smart University Resource Optimizer.app"

bash packaging/scripts/prepare_source.sh
APP_SRC_DIR="$ROOT/build/src" APP_VERSION="$VERSION" "$PY" -m PyInstaller --noconfirm --clean \
  --distpath dist --workpath build/pyinstaller packaging/app.spec

# Smoke test the frozen binary inside the bundle.
HOME_TMP="$(mktemp -d)"
HOME="$HOME_TMP" "dist/$APP/Contents/MacOS/resource-optimizer" --self-test

# Ad-hoc sign so Apple Silicon will run it (no developer certificate needed).
codesign --force --deep --sign - "dist/$APP"

mkdir -p dist/release build/dmg
rm -rf build/dmg/*
cp -R "dist/$APP" build/dmg/
ln -s /Applications build/dmg/Applications
DMG="dist/release/ResourceOptimizer-${VERSION}-macos-${ARCH}.dmg"
# hdiutil occasionally fails with "Resource busy" on CI runners, so retry.
for i in 1 2 3 4; do
  hdiutil create -volname "Resource Optimizer" -srcfolder build/dmg -ov -format UDZO "$DMG" && break
  [ "$i" = 4 ] && exit 1
  sleep $((i * 5))
done
ls -lh dist/release
