#!/usr/bin/env bash
# Build the Linux desktop app: a .tar.gz of the app folder and a .deb package.
# Output goes to dist/release/.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
VERSION="${APP_VERSION:-1.0.0}"
ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
PY="${PYTHON:-python3}"

bash packaging/scripts/prepare_source.sh
APP_SRC_DIR="$ROOT/build/src" APP_VERSION="$VERSION" "$PY" -m PyInstaller --noconfirm --clean \
  --distpath dist --workpath build/pyinstaller packaging/app.spec

# Smoke test: the frozen app must pass the built-in verification suite.
HOME_TMP="$(mktemp -d)"
XDG_DATA_HOME="$HOME_TMP" dist/resource-optimizer/resource-optimizer --self-test

mkdir -p dist/release
TARBALL="dist/release/resource-optimizer-${VERSION}-linux-${ARCH}.tar.gz"
tar -C dist -czf "$TARBALL" resource-optimizer

# .deb: app in /opt, launcher in /usr/bin, menu entry + icon.
PKG="build/deb/resource-optimizer"
rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" "$PKG/usr/share/applications" \
         "$PKG/usr/share/icons/hicolor/scalable/apps"
cp -r dist/resource-optimizer "$PKG/opt/resource-optimizer"
ln -s /opt/resource-optimizer/resource-optimizer "$PKG/usr/bin/resource-optimizer"
cp packaging/linux/resource-optimizer.desktop "$PKG/usr/share/applications/"
cp packaging/linux/resource-optimizer.svg "$PKG/usr/share/icons/hicolor/scalable/apps/"
cat > "$PKG/DEBIAN/control" <<CTRL
Package: resource-optimizer
Version: ${VERSION}
Section: education
Priority: optional
Architecture: ${ARCH}
Maintainer: CSC 305 Team 6 <noreply@example.com>
Description: Smart University Resource Optimizer
 Book university labs and study rooms, search rooms in plain English,
 match hardware to coursework and forecast busy hours.
CTRL
dpkg-deb --root-owner-group --build "$PKG" "dist/release/resource-optimizer_${VERSION}_${ARCH}.deb"
ls -lh dist/release
