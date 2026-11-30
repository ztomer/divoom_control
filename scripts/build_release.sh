#!/usr/bin/env bash
# build_release.sh — build the self-contained Divoom.app + Divoom-v<version>.dmg
# for the Homebrew cask, via PyInstaller. macOS only.
#
# PyInstaller (not py2app): pywebview's WKWebView renders blank inside a py2app
# bundle (file:// loads are blocked there); PyInstaller is pywebview's supported
# packager and renders correctly. The spec is divoom.spec.
#
# Produces (under dist/):
#   Divoom.app                 — self-contained (Python + deps + Rust daemon/menubar)
#   Divoom-v<version>.dmg       — the cask artifact
#   Divoom-v<version>.dmg.sha256
#
# Usage:
#   python3 -m venv .buildvenv
#   .buildvenv/bin/pip install -e '.[gui]' -r requirements-build.txt
#   scripts/build_release.sh [path-to-build-venv-python]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT}"
# shellcheck source=/dev/null
. "${GOH_DIR:-${HOME}/Projects/gates_of_heck}/tui/lib.sh"

# shellcheck source=scripts/lib/platform_gate.sh
. "${ROOT}/scripts/lib/platform_gate.sh"
divoom_platform_gate macos "the signed .app and .dmg are macOS artifacts"

PYBUILD="${1:-${ROOT}/.buildvenv/bin/python}"
PYINSTALLER_PIN_FILE="${ROOT}/requirements-build.txt"
[[ -f "${PYINSTALLER_PIN_FILE}" ]] || { echo "ERROR: PyInstaller pin file missing: ${PYINSTALLER_PIN_FILE}." >&2; exit 1; }
PYINSTALLER_PIN="$(grep -i '^pyinstaller' "${PYINSTALLER_PIN_FILE}" | sed -n '1p' | tr -d '[:space:]')"
[[ -n "${PYINSTALLER_PIN}" ]] || { echo "ERROR: no pyinstaller== pin in ${PYINSTALLER_PIN_FILE}." >&2; exit 1; }
if [[ ! -x "${PYBUILD}" ]]; then
  echo "Build venv python not found at ${PYBUILD}." >&2
  echo "Create it:  python3 -m venv .buildvenv && .buildvenv/bin/pip install -e '.[gui]' -r requirements-build.txt" >&2
  exit 1
fi
if ! "${PYBUILD}" -c "import PyInstaller" 2>/dev/null; then
  echo "PyInstaller not in the build venv: ${PYBUILD} -m pip install -r ${PYINSTALLER_PIN_FILE}" >&2
  exit 1
fi
# Enforce the pinned version: a venv carrying a different PyInstaller must not
# silently produce a bundle whose file list and sizes differ from the pin.
INSTALLED_PYINSTALLER="$("${PYBUILD}" -c "import PyInstaller; print(PyInstaller.__version__)")"
PINNED_PYINSTALLER_VERSION="${PYINSTALLER_PIN#pyinstaller==}"
PINNED_PYINSTALLER_VERSION="${PINNED_PYINSTALLER_VERSION#PyInstaller==}"
if [[ "${INSTALLED_PYINSTALLER}" != "${PINNED_PYINSTALLER_VERSION}" ]]; then
  echo "ERROR: PyInstaller ${INSTALLED_PYINSTALLER} != pinned ${PINNED_PYINSTALLER_VERSION}." >&2
  echo "       Install the pinned version: ${PYBUILD} -m pip install -r ${PYINSTALLER_PIN_FILE}" >&2
  exit 1
fi

VERSION="$(grep -m1 '^version' pyproject.toml | sed -E 's/.*"(.*)".*/\1/')"
export DIVOOM_BUILD_VERSION="${VERSION}"
echo "Building Divoom Control v${VERSION} (PyInstaller)"

# 1. Native Rust daemon + menubar — bundled INSIDE the .app (divoom.spec collects
#     them under bin/); the GUI spawns them at runtime.
if ! command -v cargo >/dev/null 2>&1 && [ -x "${HOME}/.cargo/bin/cargo" ]; then
  export PATH="${HOME}/.cargo/bin:${PATH}"
fi
command -v cargo >/dev/null 2>&1 || { echo "ERROR: cargo not found (needed for divoomd/divoom-menubar)." >&2; exit 1; }
# The now-playing helper (MediaRemote host dylib + its perl loader), shipped
# next to the daemon inside the bundle.
info "building now-playing helper"
bash scripts/build_nowplaying_helper.sh >/dev/null

info "building native rust daemon (divoomd)"
( cd divoomd && cargo build --release )
info "building native rust menubar (divoom-menubar)"
cargo build --release -p divoom-menubar

# 2. App icon → packaging/Divoom.icns (regenerate so it always matches source).
info "generating app icon (.icns)"
"$(dirname "$0")/make_icns.sh"

# 3. PyInstaller build → dist/Divoom.app.
info "pyinstaller build"
rm -rf build dist
"${PYBUILD}" -m PyInstaller --noconfirm --distpath dist --workpath build divoom.spec

APP="dist/Divoom.app"
[[ -d "${APP}" ]] || { echo "ERROR: PyInstaller did not produce ${APP}." >&2; exit 1; }

# 2b. Ensure the bundled Rust binaries are executable (PyInstaller datas can drop +x).
for b in divoomd divoom-menubar libnp_helper.dylib np_load.pl; do
  f="${APP}/Contents/Frameworks/bin/${b}"
  if [[ -f "${f}" ]]; then
    chmod +x "${f}"
    info "bundled ${b}: $(ls -lh "${f}" | awk '{print $5}')"
  else
    echo "WARN: ${b} not bundled (expected ${f})." >&2
  fi
done

# 2c. The bundled binaries must report the app version. This is the LAST moment
# a mismatch is fixable: `binary_resolver.resolve` deliberately uses a bundled
# binary even when it cannot confirm the version, because "rebuild" is not an
# action available to someone running an installed app. That leniency is only
# safe if the build refuses to produce a bundle with the wrong binary in it.
#
# Checked against the BUNDLE, not target/ — those are two different artifacts,
# and PyInstaller copies rather than links, so a collection that picked up a
# stale file would be invisible to a target/-only check.
info "verifying bundled binary versions"
BUNDLE_VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")"
for b in divoomd divoom-menubar; do
  f="${APP}/Contents/Frameworks/bin/${b}"
  [[ -f "${f}" ]] || continue
  got="$("${f}" --version 2>/dev/null | awk '{print $2}')"
  if [[ "${got}" != "${BUNDLE_VERSION}" ]]; then
    echo "ERROR: bundled ${b} reports '${got:-<nothing>}', expected ${BUNDLE_VERSION}." >&2
    echo "       A DMG built from this would ship a daemon that disagrees with its own app." >&2
    exit 1
  fi
  ok "${b} ${got}"
done

# 2d. The long-lived helpers become helper APPS, opened through LaunchServices
# so a quit app's record is not kept alive by them (D.HELPER, P1.18).
info "wrapping the helpers in helper apps"
DIVOOM_HELPER_VERSION="${BUNDLE_VERSION}" bash "$(dirname "$0")/make_helper_apps.sh" "${APP}"

# 2e. The preview widgets (WG.5): one SpaceBarKit widget per paired panel, a helper app of its own,
# so the release and the cask install carry it at this version. It only reads the daemon.
info "building the preview widgets (widget/)"
bash widget/build.sh "${APP}/Contents/Helpers"
[[ -x "${APP}/Contents/Helpers/Divoom Preview Widgets.app/Contents/MacOS/DivoomPreviewWidget" ]] \
  || { echo "ERROR: the preview widgets are not in ${APP}/Contents/Helpers." >&2; exit 1; }

# 3. Guard: the reverse-engineered APK / references must never be in the bundle.
# `-print -quit`, not `| grep -q .`: under pipefail grep's early exit SIGPIPEs
# find, the pipeline reads as false, and a bundle full of leaks passed (proven
# 2026-10-08 against 20,000 planted files).
if [ -n "$(find "${APP}" \( -iname '*smali*' -o -path '*references*' -o -iname '*.apk' \) -print -quit)" ]; then
  echo "ERROR: reverse-engineered references leaked into the bundle — aborting." >&2
  exit 1
fi

# 4. Re-sign the whole bundle (covers the chmod'd binaries + the .app's
#    Info.plist BT usage strings → TCC attributes Bluetooth to com.divoom.control).
#    With the local identity present the grant survives rebuilds; ad-hoc
#    otherwise (scripts/codesign_identity.sh decides, in one place).
info "codesigning (deep)"
# shellcheck source=scripts/codesign_identity.sh
. "$(dirname "$0")/codesign_identity.sh"
divoom_codesign "${APP}" 2>/dev/null \
  && echo "   signed" || echo "   WARN: codesign failed (unsigned bundle still runs locally)"

# 5. .dmg (plain folder image with an /Applications symlink for drag-install).
DMG="dist/Divoom-v${VERSION}.dmg"
info "packaging ${DMG}"
# `diskutil image create from`, not `hdiutil create`: macOS 27 deprecates the
# latter, and the warning is the only notice before it becomes unavailable.
STAGE="$(mktemp -d)"
cp -R "${APP}" "${STAGE}/"
ln -s /Applications "${STAGE}/Applications"
rm -f "${DMG}"
diskutil image create from --format UDZO --volumeName "Divoom Control" \
  "${STAGE}" "${DMG}" >/dev/null
rm -rf "${STAGE}"

# 6. sha256 for the cask.
shasum -a 256 "${DMG}" | tee "${DMG}.sha256"
echo "Done: ${DMG}"
