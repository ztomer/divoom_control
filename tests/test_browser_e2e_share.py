"""browser_e2e.sh sizes its xdist run at goh's worker share (DV.BROWSERSHARE).

It ran a fixed `-n 8`, each worker a Camoufox, whatever the admission gave the
gate: GOH.LOADSOURCE measured this push gate at 4137 CPU-s in 798 s (5.2 cores,
40% of a goh pin sweep, 2026-11-19) and its Camoufox workers as the top CPU
group at load 162 on 16 cores. The count now defaults to GOH_GATE_WORKERS (goh
lib/worker_share.sh `goh_workers`); DIVOOM_BROWSER_WORKERS still overrides it
(CI passes 0, serial).
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "browser_e2e.sh"


def _run(tmp_path: Path, extra_env: dict[str, str]) -> tuple[str, list[str]]:
    """Run browser_e2e.sh with python3 faked; return its output and the pytest calls."""
    log = tmp_path / "calls.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "python3"
    fake.write_text(f'#!/bin/sh\necho "python3 $*" >> "{log}"\nexit 0\n')
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", NO_COLOR="1")
    env.pop("DIVOOM_BROWSER_WORKERS", None)
    env.update(extra_env)
    r = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    assert r.returncode == 0, r.stderr[-400:]
    calls = [c for c in log.read_text().splitlines() if c.startswith("python3 -m pytest")]
    return r.stdout + r.stderr, calls


def _workers(call: str) -> str | None:
    words = call.split()
    return words[words.index("-n") + 1] if "-n" in words else None


def test_the_run_takes_the_gate_share(tmp_path: Path) -> None:
    out, calls = _run(tmp_path, {"GOH_GATE_WORKERS": "3"})
    assert [_workers(c) for c in calls] == ["3"], calls
    assert "-n 3" in out, out


def test_the_run_holds_only_the_tests_that_open_a_browser(tmp_path: Path) -> None:
    _, calls = _run(tmp_path, {"GOH_GATE_WORKERS": "3"})
    assert ["--browser-only" in c.split() for c in calls] == [True], calls


def test_the_caller_still_sets_the_count(tmp_path: Path) -> None:
    _, calls = _run(tmp_path, {"GOH_GATE_WORKERS": "3", "DIVOOM_BROWSER_WORKERS": "0"})
    assert [_workers(c) for c in calls] == ["0"], calls
