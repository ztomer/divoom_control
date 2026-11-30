#!/usr/bin/env bash
# fetch_spacebarkit.sh -- place the PINNED SpaceBarKit release where Package.swift reads it
# (ZoneWM D-0361, ZW.SBKPIN).
#
#   widget/fetch_spacebarkit.sh     extract the tag SpaceBarKit.pin names into widget/.pins/SpaceBarKit
#
# The widget links SpaceBarKit, which lives in ZoneWM's tree (Packages/SpaceBarKit). It used to be a
# path dependency on the ZoneWM working tree beside this checkout, so every ZoneWM commit and every
# uncommitted edit there was a silent breaking change here (WG.SIZE, 2026-11-11). Now the widget
# builds the files of ONE ZoneWM release tag, read from ZoneWM's git object store with
# `git archive`: nothing in ZoneWM's working tree, committed after the tag or not committed at all,
# reaches this build. Adopting a newer SpaceBarKit is a deliberate edit of SpaceBarKit.pin, both
# lines together, in a commit of this repository.
#
# The tag must still name the pinned commit: a tag that moved is refused, never followed.
# SPACEBARKIT_ZONEWM names the ZoneWM clone (default: ZoneWM beside this repository's MAIN checkout,
# so a push export's worktree finds the same one); SPACEBARKIT_PIN and SPACEBARKIT_PINS_DIR stand in
# for the pin file and the extraction root, the seams the tests drive.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GOH="${GOH_DIR:-${GOH:-$HOME/Projects/gates_of_heck}}"
# shellcheck source=/dev/null
. "$GOH/tui/lib.sh"

pin="${SPACEBARKIT_PIN:-$HERE/SpaceBarKit.pin}"
pins="${SPACEBARKIT_PINS_DIR:-$HERE/.pins}"
[ -f "$pin" ] || die "no SpaceBarKit pin at $pin"
tag="$(sed -n 's/^SPACEBARKIT_TAG=//p' "$pin")"
commit="$(sed -n 's/^SPACEBARKIT_COMMIT=//p' "$pin")"
[ -n "$tag" ] && [ -n "$commit" ] || die "$pin must set SPACEBARKIT_TAG and SPACEBARKIT_COMMIT"

if [ -n "${SPACEBARKIT_ZONEWM:-}" ]; then
    zonewm="$SPACEBARKIT_ZONEWM"
else
    common="$(git -C "$HERE" rev-parse --path-format=absolute --git-common-dir)"
    zonewm="$(dirname "$(dirname "$common")")/ZoneWM"
fi
# ZoneWM is a FOREIGN repository: a hook's GIT_* environment names this one, never it.
zgit() { env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_COMMON_DIR -u GIT_OBJECT_DIRECTORY \
    -u GIT_ALTERNATE_OBJECT_DIRECTORIES -u GIT_PREFIX git -C "$zonewm" "$@"; }
[ -d "$zonewm" ] || die "no ZoneWM clone at $zonewm (clone it beside this repository, or set SPACEBARKIT_ZONEWM)"
got="$(zgit rev-parse --verify --quiet "refs/tags/$tag^{commit}")" \
    || die "ZoneWM at $zonewm has no tag $tag (git -C $zonewm fetch --tags)"
[ "$got" = "$commit" ] \
    || die "ZoneWM's tag $tag names $got, the pin says $commit: a tag that moved is refused, never followed"

dest="$pins/SpaceBarKit"   # fixed, and the directory name is the package identity SwiftPM keys on
mkdir -p "$pins"
fresh="$(mktemp -d "$pins/.fetch.XXXXXX")"
trap 'rm -rf "$fresh"' EXIT
# -m stamps the files NOW, not with the tag's commit time: a bumped kit's sources would otherwise look
# no newer than the last build's products, and a warm build keeps linking the old release.
zgit archive "$commit" Packages/SpaceBarKit | tar -x -m -C "$fresh" --strip-components 2
[ -f "$fresh/Package.swift" ] || die "ZoneWM $tag holds no Packages/SpaceBarKit/Package.swift"
# Replaced only when it differs, so an unchanged pin keeps its mtimes and SwiftPM's build stays warm;
# an in-place edit of the extraction is overwritten, never built.
if [ -d "$dest" ] && diff -rq "$fresh" "$dest" > /dev/null 2>&1; then
    rm -rf "$fresh"
else
    rm -rf "$dest"
    mv "$fresh" "$dest"
fi
# Only the pinned release stays: a stale extraction is never something a manifest could name.
for old in "$pins"/*; do
    [ "$old" = "$dest" ] || rm -rf "$old"
done
ok "SpaceBarKit $tag (${commit:0:10}) from $zonewm"
