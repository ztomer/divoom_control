#!/usr/bin/env bash
# test.sh -- make widget/ ready for the house Swift layer (WG.5): place the pinned SpaceBarKit release.
# tools/gate.sh --full runs it, then "$GOH/gates/swift_gate.sh" ./widget on exit 0.
#
# SpaceBarKit lives only in the private ZoneWM repository, whose clone the hosted runner does not
# have: there, and only there, this says so and exits 3, which tools/gate.sh reads as "not here";
# the local push gate, which has the clone, is the widget's runner (koffee_big and token-pool run
# theirs the same way).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GOH="${GOH_DIR:-${GOH:-$HOME/Projects/gates_of_heck}}"
# shellcheck source=/dev/null
. "$GOH/tui/lib.sh"

if [ "${GITHUB_ACTIONS:-}" = "true" ] && [ -z "${SPACEBARKIT_ZONEWM:-}" ]; then
    warn "widget/: not built on the hosted runner (no ZoneWM clone for the pinned SpaceBarKit); the local push gate builds and tests it"
    exit 3
fi
"$HERE/fetch_spacebarkit.sh"
