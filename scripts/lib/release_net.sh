#!/usr/bin/env bash
# release_net.sh -- every network step of scripts/release.sh runs under a deadline
# (DV.RELEASEGHBOUND). Sourced, not run:
#
#   . "$ROOT/scripts/lib/release_net.sh"
#   divoom_net <seconds> <step> [--quiet] -- CMD [ARG...]
#   divoom_github_release <tag> <dmg> <repo> <notes-file>
#
# 2026-11-30: `gh release create v0.46.0` hung 30 min at 0.6 s CPU and nothing bounded
# it; the coordinator killed it by hand. GitHub is advisory (owner 2026-11-26), so a
# hang ends here with the step's name and how to resume, exit 124 (goh
# lib/bounded_run.py, which sweeps the step's whole process group), never holding a
# ship. Re-running scripts/release.sh is the resume: every step is idempotent, and a
# release a killed create left as a DRAFT is published by the re-run.
#
# Deadlines (seconds): DIVOOM_RELEASE_NET_TIMEOUT (reads, 120),
# DIVOOM_RELEASE_UPLOAD_TIMEOUT (create/upload of the DMG, 900),
# DIVOOM_RELEASE_PUSH_TIMEOUT (a push or tap bump that runs a gate, 1800).
# Tests: tests/test_release_net_deadline.py.

DIVOOM_RELEASE_RESUME="${DIVOOM_RELEASE_RESUME:-re-run scripts/release.sh --skip-build (idempotent: the tag is kept, the DMG asset clobbered, a draft release published, the cask re-bumped)}"

divoom_net() {
  local secs="$1" step="$2" quiet=0 rc=0
  shift 2
  if [ "${1:-}" = "--quiet" ]; then quiet=1; shift; fi
  [ "${1:-}" = "--" ] && shift
  if [ "$quiet" = 1 ]; then
    python3 "${GOH_DIR:-$HOME/Projects/gates_of_heck}/lib/bounded_run.py" --timeout "$secs" --label "$step" -- "$@" >/dev/null 2>&1 || rc=$?
  else
    python3 "${GOH_DIR:-$HOME/Projects/gates_of_heck}/lib/bounded_run.py" --timeout "$secs" --label "$step" -- "$@" || rc=$?
  fi
  if [ "$rc" -eq 124 ]; then
    printf 'ERROR: %s hit its %ss deadline and was stopped (GitHub is advisory: a hang ends here, it never holds the ship).\n  Resume: %s\n' \
      "$step" "$secs" "$DIVOOM_RELEASE_RESUME" >&2
    exit 124
  fi
  return "$rc"
}

divoom_github_release() {
  local tag="$1" dmg="$2" repo="$3" notes="$4"
  local read_s="${DIVOOM_RELEASE_NET_TIMEOUT:-120}" up_s="${DIVOOM_RELEASE_UPLOAD_TIMEOUT:-900}"
  if divoom_net "$read_s" "gh release view ${tag}" --quiet -- gh release view "$tag" --repo "$repo"; then
    info "release ${tag} exists — clobbering the DMG asset"
    divoom_net "$up_s" "gh release upload ${tag}" -- gh release upload "$tag" "$dmg" --repo "$repo" --clobber
    # A create killed mid-way leaves a DRAFT with no assets, whose DMG URL 404s for the
    # cask (v0.46.0, 2026-11-30). Publishing is idempotent on a published release.
    info "publishing ${tag} (a no-op unless a killed run left it a draft)"
    divoom_net "$read_s" "gh release edit ${tag} --draft=false" -- gh release edit "$tag" --repo "$repo" --draft=false >/dev/null
  else
    info "creating GitHub release ${tag}"
    divoom_net "$up_s" "gh release create ${tag}" -- gh release create "$tag" "$dmg" --repo "$repo" --title "$tag" --notes-file "$notes"
  fi
}
