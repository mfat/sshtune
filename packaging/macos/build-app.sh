#!/bin/bash
# Build dist/sshtune.app and its DMG from the Homebrew GTK stack.
#
#   packaging/macos/build-app.sh            # from the repository root
#
# Needs (see .github/workflows/build-macos.yml): Homebrew python@3.13, gtk4,
# libadwaita, gtksourceview5, adwaita-icon-theme, pygobject3, librsvg,
# create-dmg; gtkghostty built into the Homebrew prefix
# (scripts/build-gtkghostty.sh "$(brew --prefix)"); a venv with PyInstaller
# made with --system-site-packages from that Python, active.
set -euo pipefail
cd "$(dirname "$0")/../.."

VERSION=$(python3 -c 'import sys; sys.path.insert(0, "src"); import sshtune; print(sshtune.__version__)')
case "$(uname -m)" in
    arm64) ARCH=aarch64 ;;
    *) ARCH=x86_64 ;;
esac
APP=dist/sshtune.app
DMG="dist/sshtune-${VERSION}-macos-${ARCH}.dmg"

# The app icon, from the same SVG as the Linux packages.
ICONSET=build/macos/sshtune.iconset
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
SVG=data/icons/hicolor/scalable/apps/io.github.mfat.sshtune.svg
for size in 16 32 128 256 512; do
    rsvg-convert -w $size -h $size "$SVG" -o "$ICONSET/icon_${size}x${size}.png"
    rsvg-convert -w $((size * 2)) -h $((size * 2)) "$SVG" -o "$ICONSET/icon_${size}x${size}@2x.png"
done
iconutil -c icns "$ICONSET" -o build/macos/sshtune.icns

python3 -m PyInstaller --clean --noconfirm --distpath dist --workpath build/pyinstaller \
    packaging/macos/sshtune.spec

# PyInstaller rewrites a dependency it could not resolve to @rpath/... and
# ships the bundle anyway; copy in what is missing and fail on anything left.
python3 packaging/macos/dylib_closure.py "$APP"

# Sign last (ad hoc: no Developer ID, so Gatekeeper still asks on first open),
# after every change to the bundle; a later change breaks the signature and
# downloaded copies read as "damaged".
codesign --sign - --force --deep --timestamp=none "$APP"
codesign --verify --strict --verbose=2 "$APP"

rm -f "$DMG"
create-dmg \
    --volname "sshtune" \
    --volicon build/macos/sshtune.icns \
    --window-pos 200 120 \
    --window-size 640 360 \
    --icon-size 100 \
    --icon "sshtune.app" 170 170 \
    --hide-extension "sshtune.app" \
    --app-drop-link 470 170 \
    --skip-jenkins \
    "$DMG" "$APP"
shasum -a 256 "$DMG" > "$DMG.sha256"
echo "built $APP and $DMG"
