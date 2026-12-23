#!/usr/bin/env bash
# Divoom-specific local-CI step: the Python suite under its coverage floor (the
# retired library's suite is a step of its own, scripts/legacy_tests.sh, which
# runs `py_ci.sh --legacy`: one script starts pytest, on one interpreter).
# Kept as its own script because scripts/ci_local.sh is a thin driver over
# gates_of_heck's local_ci.sh, and the floor's scope (two packages, not three)
# is something a generic runner cannot express.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=/dev/null  # goh lives outside this repo (GOH_DIR)
source "${GOH_DIR:-$HOME/Projects/gates_of_heck}/tui/lib.sh"
# shellcheck source=/dev/null  # goh's worker share (goh_workers); same as above
source "${GOH_DIR:-$HOME/Projects/gates_of_heck}/lib/worker_share.sh"

# Python version must match the committed source (.python-version), the same
# value CI reads via python-version-file. A mismatch means this gate is running
# on a different interpreter than CI.
EXPECTED_PY="$(tr -d '[:space:]' < "${ROOT}/.python-version")"
ACTUAL_PY="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
[[ "${ACTUAL_PY}" == "${EXPECTED_PY}" ]] || {
    echo "ERROR: python ${ACTUAL_PY} != committed .python-version ${EXPECTED_PY}" >&2
    exit 1
}

# The retired library's suite, and nothing else: no coverage floor (nothing in the
# product runs that code) and no daemon.
if [ "${1:-}" = "--legacy" ]; then
    workers="${DIVOOM_PY_WORKERS:-$(goh_workers)}"
    info "pytest examples/tests -n ${workers} (the retired library, standalone)"
    python3 -m pytest examples/tests -q -p no:cacheprovider -n "$workers"
    ok "legacy suite green"
    exit 0
fi

# No native dylib to build: the C encoders it produced are Rust in the daemon
# binary now (phase L4), built by the cargo step below.

# ── coverage floor (R70 P0.4) ────────────────────────────────────────────────
#
# Scoped to divoom_gui + divoom_client: the code the GUI actually SHIPS.
# `divoom_lib` is deliberately out of scope — it is reference-only (the
# protocol ground truth the Rust port was derived from), and folding it in
# would make this number a claim about a code path that is not the product.
#
# This lives here rather than in .gatesrc's GOH_PY_COV_MIN because the house
# py_gate.sh is COMMENTED OUT in tools/gate.sh — which is the whole mechanical
# reason the "coverage gate (>=95%)" this repo credited to R61 was enforced by
# nobody: the setting was real and its consumer was disabled. It also scopes
# --cov to a single pkg_dir, which cannot express "these two packages, not that
# third one".
#
# The floor binds on EVERY run (2026-10-14). It used to bind only when
# tools/camoufox_installed.py exited 0, on the theory that the browser suites
# feed this number. They do not: this pytest never passes --run-browser, so
# tests/support/browser.py:require_browser skips every browser test here
# whether or not a browser exists, and the number is the same either way. The
# browser suites run in their own step (scripts/browser_e2e.sh, in CI and in
# GOH_CI_STEPS). Meanwhile the probe answered "is the PINNED build the
# active one", so when another project moved the machine-wide camoufox cache
# to 156.0.1-beta.36 this script printed "no camoufox browser" over an
# installed browser and enforced no floor at all -- a gate that could not fail.
# Raised 89 -> 90 by R70 P5.5. The deletions removed more uncovered code
# than covered: the dead audio visualizer had 100% coverage, but the
# cloud panels (38-50%) and media_sync (31%) shrank far more. Stated out
# loud because a floor moved quietly is a floor that stops meaning
# anything.
#
# ...and then R71 P0.4 found that "90" never meant 90. coverage.py's
# should_fail_under is `round(total, precision) < fail_under`, and
# precision defaults to 0 -- so a total of 89.50 ROUNDS UP to 90 and
# passes, while 89.49 fails. Measured coverage on a clean tree is exactly
# 89.50%, i.e. the gate has been green on a 0.01-point margin against a
# floor it advertised as a full point higher.
#
# Fixed by stating the real number instead of one that rounds to it.
# NOT identical, and the first draft of this comment claimed it was --
# checked against coverage.py rather than asserted, which is the only
# reason the difference was found:
#
#   precision 0, floor 90     -> everything in [89.5, 90) passes  (0.5 slack)
#   precision 2, floor 89.5   -> everything in [89.495, 89.5) does (0.005)
#
# So this shrinks the undeserved slack by 100x; it does not abolish it.
# No precision can: `round(total, p) < floor` always lets a sliver just
# below the floor round up onto it. What changes is that the sliver is now
# far narrower than the resolution this suite can actually produce, and
# the advertised number is the one being enforced. Raise the floor
# deliberately when coverage earns it, and say the number out loud.
# R72 FINAL, 2026-08-31. Coverage is 89.30%; floor 89.2 (0.10 margin).
#
# P1.1 deleted 35 statements and the miss count did not move (402 before, 402
# after) -- i.e. every deleted statement was COVERED. That is what dead code
# looks like after Hole D: `save_preset_file` had no caller and eleven tests.
# Deleting it improved the codebase and lowered the ratio by 0.09 points, which
# is the metric being perverse, not the code getting worse.
#
# The round dropped this to 89.0 as a working margin while deleting, and P1.6
# owed the trip back up. Paid here: 89.0 -> 89.4.
#
# The full arc, out loud, because a floor that moves quietly stops meaning
# anything:
#
#   start of R71   89.50%   floor 89.5 (really ">= 89.5" -- see the rounding
#                           note above, which is what P0.4 fixed)
#   after P1.1     89.41%   deleting well-covered dead code lowers a ratio
#   after P1-P3    88.99%   ~290 more statements gone
#   R71 final      89.48%   after covering play_album / push_playlist, whose
#                           migration into the LAN funnel had left them tested
#                           only through e2e
#
# R72 continued the same arc, for the same reason:
#
#   after R72 cuts 88.94%   292 lines of dead notification polling deleted from
#                           divoom_client, plus verify_gallery_render.py's own
#                           auth/HTTP/decoder stack
#   R72 final      89.30%   after covering the two credential wrappers P1.1 had
#                           shipped with ZERO coverage -- which the floor caught
#
# Two rounds, ~730 statements of dead code removed, and the ratio is 0.20 points
# lower than where R71 started. That is the metric behaving as designed: code
# that was well covered and reachable by nothing drags the ratio DOWN when it
# goes, while the codebase gets better. Read a falling number here as a question
# v0.35.4: deleted 52 statements of well-covered dead preset methods from
# PresetsManagerMixin following Virtual Wall Arranger retirement (measured 88.74%).
# Last measured 2026-10-16: 89.01% (COV_LAST_MEASURED: 89.01 on 2026-10-16).
# Ratchet: floor = measurement rounded down to 0.1.
COV_MIN="${DIVOOM_PY_COV_MIN:-89.0}"
COV_PRECISION=2

# The daemon 11 of these tests SPAWN (P1.17). Built HERE, as CI's Python job
# builds it right before its pytest: the pre-push export has no target/, and
# borrowing a binary another step left behind is both a build output declared
# as an input (it moved those steps' proven keys) and absent whenever that step
# was proven and skipped.
# That build is BLE-enabled (the default features, as CI builds it) and would
# stay in target/debug/divoomd for every later local run (D.BLEDBG): restore the
# BLE-free dev build however this script ends, before the build can happen.
# A failed restore fails the script (the suite's own failure wins): a green run
# that left a BLE daemon behind is the defect, not a detail
# (tests/test_ci_local_leaves_ble_free_daemon.py drives both).
restore_ble_free() {
    local rc=$? restore_rc=0
    "$ROOT/scripts/ble_free_after.sh" --restore || restore_rc=$?
    [ "$rc" -ne 0 ] && exit "$rc"
    exit "$restore_rc"
}
trap restore_ble_free EXIT
info "cargo build -p divoomd --locked (the daemon the spawning tests run)"
cargo build -p divoomd --locked

# The suite runs across pytest-xdist workers (CIP.DIVOOMCONTROL, 2026-11-15): serial, this
# step was 327 s of a 953 s push gate on one core. Measured back to back at load ~87: serial
# 461 s, -n 8 72 s, both 2506 passed / 239 skipped, coverage 92.02% serial against 92.00%
# (pytest-cov combines the workers' data; the floor below binds either way).
# DIVOOM_PY_WORKERS sets the count, as DIVOOM_BROWSER_WORKERS does for the browser suites;
# 0 runs in-process. Unset, it is goh's worker share (GOH_GATE_WORKERS, DV.BROWSERSHARE), not
# a fixed 8 at any load. tests/test_py_ci_parallel.py holds the flag here.
workers="${DIVOOM_PY_WORKERS:-$(goh_workers)}"
info "pytest -n ${workers} (coverage floor ${COV_MIN}% over divoom_gui + divoom_client;" \
    "browser suites run in scripts/browser_e2e.sh, a GOH_CI_STEPS step)"
python3 -m pytest -q -n "$workers" \
    --cov=divoom_gui --cov=divoom_client \
    --cov-report=term-missing:skip-covered \
    --cov-precision="$COV_PRECISION" \
    --cov-fail-under="$COV_MIN"
