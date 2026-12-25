#!/usr/bin/env bash
#
# release.sh — one-shot release for divoom-control. In order:
#   0. check GitHub CI is green for the commit being tagged [skippable]
#      then run the plain Rust test suite (cargo test --locked): red stops here
#   1. build the DMG (scripts/build_release.sh)  [skippable]
#   2. git tag vX.Y.Z (annotated, notes from CHANGELOG) + push to origin
#   3. GitHub release on the code repo with the DMG attached
#   4. bump the Homebrew cask (version + sha256) in the tap repo
#
# The version is read from pyproject.toml — bump it there first. Idempotent:
# re-running clobbers the DMG asset, publishes a release left a draft, and
# re-bumps the cask, so a partial run is safe to resume. Every network step runs
# under a deadline (scripts/lib/release_net.sh, DV.RELEASEGHBOUND): a hung
# GitHub call ends with its step's name and this resume, exit 124.
#
# RELEASE RULE: a release is only cut when GitHub CI is green for the commit
# being tagged. The only exception is credit depletion (GitHub Actions billing
# exhaustion) — that is a money wall, not a code signal, so it does not block.
# release.sh auto-detects that failure and proceeds; use --skip-ci-check if
# detection ever misses.
#
#   scripts/release.sh                # full run
#   scripts/release.sh --skip-build   # reuse an existing dist/ DMG (faster)
#   scripts/release.sh --skip-ci-check  # skip the CI gate (only for credit depletion)
#
# Requires: gh (authenticated: `gh auth login`), the macOS build toolchain that
# scripts/build_release.sh needs, and push access to both repos below.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

REPO="ztomer/divoom_control"      # code repo — hosts the tag + release + DMG asset
                                  # (renamed from divoom_lib; the old name only redirects)
TAP="ztomer/homebrew-tap"         # cask repo
CASK_PATH="Casks/divoom-control.rb"

SKIP_BUILD=0
CHECK_CI=1
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --skip-build) SKIP_BUILD=1 ;;
    --skip-ci-check) CHECK_CI=0 ;;
    --dry-run) DRY_RUN=1 ;;
    *) echo "ERROR: unknown option: $arg" >&2; exit 1 ;;
  esac
done

# ci_gate — read GitHub CI for the commit being tagged ONCE, never waiting (EST.CIWAIT, the same rule
# as goh GOH.CIWAIT's lib/ship_verify.py ci_read and release-kit ci_step.sh). One read through
# loopctl's door (DV.CIDOOR), which judges job by job with .gatesrc's LOOP_CI_ADVISORY. Hosted CI is
# advisory (owner 2026-11-11; .loop LOOP.CIADVISORY): green tags; red or unread refuses; pending (3),
# no verdict (4) or throttled (75) tags ADVISORY when this checkout's pre-push hook is goh's push gate
# (the local record HEAD passed the full gate; loopctl tick re-reads the run) and refuses without one.
# The loud way past a CI that cannot run is --skip-ci-check.
# goh's hook shim (GOH.CLASS.ROLLOUT) names no gate: it execs goh's gates/hook.sh, which runs
# push_gate.sh for pre-push, so either name marks the hook as goh's push gate (the shim alone was
# read as "not gated" and refused v0.46.1 on a pending CI, 2026-12-08).
ci_push_gated() {
  local hook
  hook="$(git rev-parse --git-path hooks/pre-push 2>/dev/null)" || return 0
  [ -f "$hook" ] && grep -qE 'gates/(push_gate|hook)\.sh' "$hook" 2>/dev/null && printf '%s' "$hook"
  return 0
}
ci_gate() {
  local sha="$1" verdict rc=0 hook state
  echo "→ checking GitHub CI status for ${sha} (one read, never a wait)"
  verdict="$(divoom_net "${DIVOOM_RELEASE_NET_TIMEOUT:-120}" "loopctl ci ${sha}" -- python3 "${DIVOOM_LOOPCTL:-$HOME/Projects/.loop/tools/loopctl.py}" ci "$sha" --repo divoom-control 2>&1)" || rc=$?
  case "$rc" in
    0) echo "  ✓ ${verdict}"; return 0 ;;
    124) echo "${verdict}" >&2; exit 124 ;;
    3) state="still pending" ;;
    4) state="has no run yet" ;;
    75) state="unreadable: GitHub is throttled" ;;
    *) echo "  ERROR: ${verdict}. Refusing to cut a release on a CI that is red or unread." >&2
       echo "  (If CI cannot run at all, e.g. credit depletion, re-run with --skip-ci-check.)" >&2; exit 1 ;;
  esac
  hook="$(ci_push_gated)"
  if [ -z "$hook" ]; then
    echo "  ERROR: ${verdict}. CI ${state} and this checkout's pre-push hook is not goh's push gate," >&2
    echo "  so nothing local says HEAD was gated -- re-run the release once CI has run, or --skip-ci-check." >&2
    [ "$rc" = 75 ] && exit 75
    exit 1
  fi
  echo "  ⚠ ${verdict}. CI ${state}: advisory, tagged on the local push gate (${hook}); loopctl tick re-reads the run."
}

VERSION="$(python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")"
TAG="v${VERSION}"
DMG="dist/Divoom-${TAG}.dmg"      # name MUST match the cask url (Divoom-v#{version}.dmg)

echo "→ release ${TAG}  (repo ${REPO}, tap ${TAP})"

# ── preflight ───────────────────────────────────────────────────────────────
command -v gh >/dev/null || { echo "ERROR: gh CLI required (brew install gh)" >&2; exit 1; }
# Every network step below runs under a deadline and names its resume on expiry (DV.RELEASEGHBOUND).
# shellcheck source=scripts/lib/release_net.sh
. "$ROOT/scripts/lib/release_net.sh"
divoom_net "${DIVOOM_RELEASE_NET_TIMEOUT:-120}" "gh auth status" --quiet -- gh auth status || { echo "ERROR: gh not authenticated — run: gh auth login" >&2; exit 1; }
if [ -n "$(GIT_OPTIONAL_LOCKS=0 git status --porcelain --untracked-files=no)" ]; then
  echo "⚠ working tree has uncommitted TRACKED changes — the tag will point at HEAD," >&2
  echo "  which does not include them. Commit or stash first, or press Ctrl-C." >&2
  sleep 3
fi
# The tagged commit must be HEAD of local main AND on origin/main (D.RELTAG): a hard
# refusal, never a warning. DIVOOM_RELEASE_GATE_ONLY stops here, for the tests.
# shellcheck source=/dev/null # goh's tui/lib.sh: outside this repo; gates_of_heck lints it
. "${GOH_DIR:-$HOME/Projects/gates_of_heck}/tui/lib.sh"
# shellcheck source=scripts/lib/release_branch_gate.sh
. "$ROOT/scripts/lib/release_branch_gate.sh"
divoom_release_branch_gate
[ -z "${DIVOOM_RELEASE_GATE_ONLY:-}" ] || exit 0

# Dry-run the push gate's tag check NOW, before the CI wait and the build. The
# pre-push hook refuses a tag whose commit declares no matching version, and it
# only finds out at `git push origin <tag>` -- step 3, after everything slow.
# v0.41.1 hit exactly that: the root Cargo.toml is a workspace with no version,
# and .gatesrc did not say where the version lives. Same check, same .gatesrc,
# read in a child shell so its keys do not leak into this one.
GOH="${GOH_DIR:-$HOME/Projects/gates_of_heck}"
NULL_SHA=0000000000000000000000000000000000000000
printf 'refs/tags/%s %s refs/tags/%s %s\n' "$TAG" "$(git rev-parse HEAD)" "$TAG" "$NULL_SHA" \
  | (set -a; [ ! -f .gatesrc ] || . ./.gatesrc; set +a
     bash "$GOH/gates/goh.sh" tag-version --root . --refs-file -) \
  || { echo "ERROR: the pre-push tag check would refuse ${TAG}; declare the version" >&2
       echo "  sources in .gatesrc (GOH_TAG_VERSION_SOURCES) -- nothing built or tagged." >&2; exit 1; }

# Release rule: only cut when GitHub CI is green for the commit being tagged
# (a billing-depleted CI is not green either; --skip-ci-check is the loud way past). See ci_gate above.
if [ "$CHECK_CI" -eq 1 ]; then
  ci_gate "$(git rev-parse HEAD)"
else
  echo "→ skipping CI check (--skip-ci-check)"
fi
# DIVOOM_RELEASE_CI_ONLY stops here, for the tests of ci_gate (nothing is built or tagged).
[ -z "${DIVOOM_RELEASE_CI_ONLY:-}" ] || exit 0

# The Rust suite as cargo itself runs it, doc tests included. A push runs the same tests once, in the
# coverage step, so this is the plain run's one place (DV.DIVOOMDSUITETWICE): before anything is built or
# tagged, and a red test ends the release here.
info "running the plain Rust test suite"
./scripts/ble_free_after.sh cargo test --locked

# ── 1. build DMG ────────────────────────────────────────────────────────────
if [ "$SKIP_BUILD" -eq 1 ] && [ -f "$DMG" ]; then
  echo "→ reusing existing ${DMG}"
else
  echo "→ building ${DMG}"
  bash scripts/build_release.sh
fi
[ -f "$DMG" ] || { echo "ERROR: ${DMG} not found after build" >&2; exit 1; }
SHA="$(shasum -a 256 "$DMG" | awk '{print $1}')"
echo "  sha256 ${SHA}"

# ── 2. release notes: every CHANGELOG section newer than the last published
#      release (so a catch-up release covers all of it; a normal release is just
#      the one new section). ──────────────────────────────────────────────────
rc=0
LAST="$(divoom_net "${DIVOOM_RELEASE_NET_TIMEOUT:-120}" "gh release list" -- gh release list --repo "$REPO" -L 1 --json tagName --jq '.[0].tagName')" || rc=$?
[ "$rc" -ne 124 ] || exit 124   # divoom_net named the step and the resume (in the subshell)
[ "$rc" -eq 0 ] || LAST=""      # no prior release read: the notes are this version's section
NOTES="$(mktemp)"
trap 'rm -f "$NOTES"' EXIT
VER="$VERSION" LAST="${LAST#v}" python3 - > "$NOTES" <<'PY'
import os, re
ver = os.environ["VER"]; last = os.environ.get("LAST", "")
text = open("CHANGELOG.md").read()
start = re.search(r'^## v%s\b' % re.escape(ver), text, re.M)
if not start:
    print(f"Release {ver}"); raise SystemExit
end = None
if last:
    e = re.search(r'^## v%s\b' % re.escape(last), text, re.M)
    if e:
        end = e.start()
if end is None:  # no known prior release → just this one section
    nxt = re.search(r'(?m)^## v', text[start.end():])
    end = start.end() + nxt.start() if nxt else len(text)
print(text[start.start():end].strip())
PY

# ── 3. git tag + push ───────────────────────────────────────────────────────
if git rev-parse "$TAG" >/dev/null 2>&1; then
  echo "→ tag ${TAG} already exists (leaving it)"
else
  echo "→ tagging ${TAG} at $(git rev-parse --short HEAD)"
  git tag -a "$TAG" -F "$NOTES"
fi
echo "→ pushing tag to origin"
divoom_net "${DIVOOM_RELEASE_PUSH_TIMEOUT:-1800}" "git push origin ${TAG}" -- git push origin "$TAG"

# ── 4. GitHub release (+ DMG asset) ─────────────────────────────────────────
# scripts/lib/release_net.sh: view, then upload+publish an existing (maybe draft) release or create it.
divoom_github_release "$TAG" "$DMG" "$REPO" "$NOTES"

# ── 5. bump the Homebrew cask (version + sha256) ────────────────────────────
# Goes through the tap's OWN gate: tap_bump.sh clones the tap, moves the version,
# every url and every sha256, commits, runs the tap's tools/gate.sh --full, and
# pushes the commit pinned. A red gate pushes nothing. --dry-run shows the gate
# step without pushing.
echo "→ bumping cask ${TAP}/${CASK_PATH} → ${VERSION}"
TAP_BUMP_ARGS=(--tap "${TAP}" --cask divoom-control --tag "${TAG}" --artifact "${DMG}")
if [ "${DRY_RUN}" = "1" ]; then
  TAP_BUMP_ARGS+=(--dry-run)
fi
divoom_net "${DIVOOM_RELEASE_PUSH_TIMEOUT:-1800}" "tap_bump.sh ${TAG}" -- "${GOH_DIR:-$HOME/Projects/gates_of_heck}/tools/release-kit/tap_bump.sh" "${TAP_BUMP_ARGS[@]}"

echo ""
echo "✓ released ${TAG}"
echo "  release: https://github.com/${REPO}/releases/tag/${TAG}"
echo "  install: brew install --cask ztomer/tap/divoom-control"
