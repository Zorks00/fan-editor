#!/usr/bin/env bash
# Build the archive that "fanedit update" and the app's Update button install.
#   scripts/make-release.sh   ->  dist/fan-editor-VERSION.tar.gz and its SHA-256
# Then publish it as a GitHub release tagged vVERSION (GitHub records the fingerprint).
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)"
mkdir -p dist
git archive --format=tar --prefix="fan-editor-$VERSION/" HEAD | gzip -n -9 > "dist/fan-editor-$VERSION.tar.gz"
# Same file under a fixed name, so the README's download link always gets the latest release.
cp "dist/fan-editor-$VERSION.tar.gz" "dist/fan-editor.tar.gz"
cp scripts/get.sh dist/install.sh  # the one-line installer in the README
sha256sum "dist/fan-editor-$VERSION.tar.gz"
echo "Publish: gh release create v$VERSION dist/fan-editor-$VERSION.tar.gz dist/fan-editor.tar.gz dist/install.sh"
