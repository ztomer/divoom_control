#!/usr/bin/env bash
# The retired library's own suite (examples/divoom_legacy + examples/tests,
# standalone since 2026-09-14). Nothing in the product runs that code, so it is in
# no coverage floor; it stays green because it is the executable spec the
# device_call parity and positional-args gates read their signatures from.
#
# A step of its own (DV.TESTLEGACYSCOPE): .gatesrc declares what it reads as
# `[scope=...]`, so a push that changes none of it says "NOT RUN, not passed" for
# this step, and a release runs it whatever changed. The suite holds that list
# complete itself (examples/tests/support/scope_guard.py).
set -euo pipefail

exec "${BASH_SOURCE[0]%/*}/py_ci.sh" --legacy
