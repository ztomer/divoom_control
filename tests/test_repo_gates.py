"""Regression tests for tools/repo_gates.sh — layer 3 of the pre-push gate.

**What these pin, and why it is worth pinning.** Until R71 P0.1,
`tools/gate.sh --full` ran `structural.sh` and nothing else: four checks
(emoji, conflict markers, file length, disk hygiene). The rust and python
layers were commented out, so `pre-push` ran no clippy, no tests, neither
coverage floor, and none of the nine `tools/check_*.py` gates — the 17-step
list in `.gatesrc` executed only when a human typed `./scripts/ci_local.sh`.

That hole was invisible because *nothing failed*. A gate that is not wired in
reports nothing at all, which from the outside is indistinguishable from a gate
that is wired in and passing. So the wiring itself needs a test, or it can be
un-commented back out and no suite would notice.

**The wiring test uses the recursion guard as its probe.** Running
`gate.sh --full` for real means running the whole CI, which is not something a
unit test can do. But presetting `DIVOOM_IN_REPO_GATES` makes `repo_gates.sh`
abort immediately with exit 2 — so if `gate.sh --full` reaches it, we see that
exact failure in milliseconds, and if the layer-3 line is ever deleted the test
goes green-path and fails the assertion. One mechanism, two properties.

Both directions are pinned throughout: `--staged` must NOT reach layer 3 (the
pre-commit hook stays deliberately narrow), and fast mode must both announce
what it skipped and actually skip it.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
REPO_GATES = REPO / "tools" / "repo_gates.sh"
GATE = REPO / "tools" / "gate.sh"

# The gate scripts shell out to gates_of_heck for the TUI and the structural
# layer. Where it is absent (a bare CI image), these tests have nothing to
# describe -- skip honestly rather than assert on a broken environment.
GOH = Path(os.environ.get("GOH_DIR", Path.home() / "Projects" / "gates_of_heck"))
requires_goh = pytest.mark.skipif(
    not (GOH / "tui" / "lib.sh").is_file(),
    reason=f"gates_of_heck not present at {GOH}",
)


def _run(script: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.pop("DIVOOM_GATE_FAST", None)
    e.pop("DIVOOM_IN_REPO_GATES", None)
    e.update(env)
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=REPO,
        env=e,
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
        check=False,
    )


def test_repo_gates_is_executable_and_parses():
    """A layer that cannot execute is a layer that silently does nothing."""
    assert REPO_GATES.is_file(), "tools/repo_gates.sh is missing"
    assert os.access(REPO_GATES, os.X_OK), "tools/repo_gates.sh is not executable"
    r = subprocess.run(
        ["bash", "-n", str(REPO_GATES)], capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False
    )
    assert r.returncode == 0, r.stderr


@requires_goh
def test_recursion_guard_fires():
    """Re-entry aborts loudly instead of fork-bombing the push."""
    r = _run(REPO_GATES, "--dry-run", DIVOOM_IN_REPO_GATES="1")
    assert r.returncode == 2, f"expected exit 2, got {r.returncode}\n{r.stdout}{r.stderr}"
    assert "re-entered" in (r.stdout + r.stderr)


def _wiring_goh(tmp_path: Path) -> str:
    """A GOH_DIR whose structural layer passes at once, for the wiring tests.

    They ask whether `tools/gate.sh` reaches layer 3, not whether the house's
    structural gates pass. Run against the real goh, `--full` first ran the
    whole structural layer (and, on a fresh CI runner, built goh's binary):
    two minutes before layer 3 was reached, and CI's `test` job timed out at
    120 s the day it first had goh (2026-11-01). The house TUI is linked in,
    since the scripts speak through it.
    """
    stub = tmp_path / "goh"
    (stub / "gates").mkdir(parents=True)
    (stub / "gates" / "structural.sh").write_text('#!/usr/bin/env bash\necho "structural $*"\n')
    (stub / "gates" / "structural.sh").chmod(0o755)
    (stub / "tui").symlink_to(GOH / "tui")
    return str(stub)


@requires_goh
def test_gate_full_reaches_layer_three(tmp_path):
    """THE wiring test. If `--full` stops at structural.sh again, this fails.

    The guard is preset and the structural layer is a stub (`_wiring_goh`), so
    reaching repo_gates.sh costs milliseconds instead of a full CI run — and its exit 2 is proof of arrival that a green run
    could not give us (a green `--full` looks identical whether layer 3 ran or
    was commented out, which is exactly how the hole survived).
    """
    r = _run(GATE, "--full", DIVOOM_IN_REPO_GATES="1", GOH_DIR=_wiring_goh(tmp_path))
    combined = r.stdout + r.stderr
    assert "re-entered" in combined, (
        "tools/gate.sh --full did not reach tools/repo_gates.sh — layer 3 is "
        f"not wired.\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
    )
    assert r.returncode != 0


@requires_goh
def test_gate_staged_does_not_reach_layer_three(tmp_path):
    """Pre-commit stays narrow: staged scope must not run the whole CI."""
    r = _run(GATE, "--staged", DIVOOM_IN_REPO_GATES="1", GOH_DIR=_wiring_goh(tmp_path))
    assert "re-entered" not in (r.stdout + r.stderr), (
        "tools/gate.sh --staged reached layer 3; the pre-commit hook is supposed to be the fast, staged-only scope"
    )
    # A gate that died before its first step also "did not reach layer 3": the structural
    # layer must have run at this scope, and the gate must have finished green.
    assert (r.returncode, r.stdout) == (0, "structural --staged\n"), r.stdout + r.stderr


# Names somebody could guess for a variable that skips the gate.
BYPASS_NAMES = ("DIVOOM_GATE_SKIP", "DIVOOM_SKIP_GATE", "SKIP_GATE", "NO_GATE")


def _dry_run(**env: str) -> tuple[list[str], str]:
    """The steps a push would run under ENV, in order, and all the gate said."""
    r = _run(REPO_GATES, "--dry-run", **env)
    said = f"set: {', '.join(env) or 'nothing'}\n{r.stdout}{r.stderr}"
    assert r.returncode == 0, said
    steps = [line for line in r.stdout.splitlines() if line.startswith("· [")]
    announced = re.search(r"(\d+) steps?\b", r.stdout)
    assert announced, f"could not read the step count:\n{said}"
    assert len(steps) == int(announced[1]), f"{announced[0]} announced, {len(steps)} listed:\n{said}"
    return steps, said


@requires_goh
def test_the_default_run_is_whole_and_no_env_var_can_skip_it():
    """There is no silent full-bypass variable, and there should not be.

    `git push --no-verify` is the bypass, and its virtue is that the person
    typing it knows they bypassed. This pins the absence of a quieter one:
    guessable names must not turn the gate into a no-op.

    The names are set together, in one run: a dry-run costs more than a hundred
    processes, and this file made seven of them (DV.SPAWNREPOGATES). Two bypasses could undo
    each other in a count, so the list itself is compared, step by step. The
    plain run is the baseline of this test and of the fast one below, and stands
    here rather than in a fixture, which every xdist worker would run again.
    """
    plain, said = _dry_run()
    assert any("./scripts/py_ci.sh" in step for step in plain), said

    bypassed, said = _dry_run(**dict.fromkeys(BYPASS_NAMES, "1"))
    assert bypassed == plain, (
        f"one of {', '.join(BYPASS_NAMES)} (all set to 1) changed the step list; a silent "
        f"full-bypass variable is exactly the hole R71 P0 closed.\n"
        f"missing: {[step for step in plain if step not in bypassed]}\n"
        f"added: {[step for step in bypassed if step not in plain]}\n{said}"
    )


@requires_goh
def test_fast_mode_announces_and_actually_skips():
    """Honest placeholder: the skip is SAID, not merely done.

    Both halves matter. An announcement without the skip is a lie in the other
    direction, and a skip without the announcement is the silent fast path this
    whole layer exists to prevent.
    """
    r = _run(REPO_GATES, "--dry-run", DIVOOM_GATE_FAST="1")
    assert r.returncode == 0, r.stdout + r.stderr
    combined = r.stdout + r.stderr
    assert "SKIPPING" in combined, f"fast mode did not announce itself:\n{combined}"
    # `./`: the step itself; the retired library's step names the script in its scope.
    assert "./scripts/py_ci.sh" not in r.stdout, "fast mode announced a skip it did not perform:\n" + r.stdout
