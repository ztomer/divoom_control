#!/bin/sh
# The Bluetooth helper of a daemon under test (DV.SPPBRIDGEDEAD): DIVOOM_PYTHON names this file, and
# the daemon runs it as `<this> <spp_bridge.py> --mac ADDRESS`. It makes no Bluetooth call. The real
# helper's first one makes macOS kill Python when the test's terminal has no Bluetooth grant, with a
# crash report and a window on the owner's screen.
case "$*" in
    *"--mac 00:00:00:00:00:03"*) exit 3 ;; # dies without a word
esac
echo '{"type": "disconnected", "error": "the stand-in reaches no panel"}'
exit 1
