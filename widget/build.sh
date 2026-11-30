#!/usr/bin/env bash
# build.sh -- build "Divoom Preview Widgets.app", divoom-control's desktop widgets (WG.5).
#
#   widget/build.sh [OUT_DIR]   build the app into OUT_DIR (default widget/build) and sign it ad hoc
#
# scripts/build_release.sh runs this and puts the app in Divoom.app/Contents/Helpers, so the release
# (and the cask install) carries it at the app's own version; nothing installs it separately.
# macOS on Apple silicon only (house rule 3): DIVOOM_WIDGET_OS / DIVOOM_WIDGET_ARCH stand in for
# uname, and DIVOOM_WIDGET_GATE_ONLY=1 stops after the platform check (the seam its test drives).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
GOH="${GOH_DIR:-${GOH:-$HOME/Projects/gates_of_heck}}"
# shellcheck source=/dev/null
. "$GOH/tui/lib.sh"

os="${DIVOOM_WIDGET_OS:-$(uname -s)}"
arch="${DIVOOM_WIDGET_ARCH:-$(uname -m)}"
case "$os/$arch" in
    Darwin/arm64) ;;
    *) die "Divoom Preview Widgets.app builds on macOS on Apple silicon only (Darwin/arm64), not $os/$arch" ;;
esac
if [ "${DIVOOM_WIDGET_GATE_ONLY:-}" = "1" ]; then
    ok "platform $os/$arch accepted"
    exit 0
fi

OUT="${1:-$HERE/build}"
NAME="Divoom Preview Widgets"
APP="$OUT/$NAME.app"

# The pinned SpaceBarKit release, never ZoneWM's working tree (ZoneWM D-0361).
"$HERE/fetch_spacebarkit.sh"

# One version: the app's (pyproject.toml), which the release bumps.
VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('$ROOT/pyproject.toml','rb'))['project']['version'])")"
[ -n "$VERSION" ] || die "cannot read the version from pyproject.toml"

# shellcheck source=/dev/null
. "$GOH/gates/swift_toolchain.sh"
goh_swift_resolve
section "$NAME.app $VERSION"
info "swift: $SWIFT ($SWIFT_ORIGIN)"
"$SWIFT" build --package-path "$HERE" -c release --product DivoomPreviewWidget -Xswiftc -warnings-as-errors
BIN="$("$SWIFT" build --package-path "$HERE" -c release --product DivoomPreviewWidget --show-bin-path)"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
install -m 755 "$BIN/DivoomPreviewWidget" "$APP/Contents/MacOS/DivoomPreviewWidget"
[ -f "$ROOT/packaging/Divoom.icns" ] && cp "$ROOT/packaging/Divoom.icns" "$APP/Contents/Resources/Divoom.icns"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key>
    <string>com.divoom.control.PreviewWidgets</string>
    <key>CFBundleName</key>
    <string>$NAME</string>
    <key>CFBundleDisplayName</key>
    <string>$NAME</string>
    <key>CFBundleExecutable</key>
    <string>DivoomPreviewWidget</string>
    <key>CFBundleIconFile</key>
    <string>Divoom</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$VERSION</string>
    <key>CFBundleVersion</key>
    <string>$VERSION</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
PLIST
codesign --force --sign - "$APP"
codesign --verify --strict "$APP" || die "the signature on $APP does not verify"
ok "built $APP"
