"""Every network step of scripts/release.sh runs under a deadline (DV.RELEASEGHBOUND).

On 2026-11-30 `gh release create v0.46.0` hung 30 min at 0.6 s CPU and nothing
bounded it; the coordinator killed it by hand, which left a DRAFT release with
no assets, and the documented re-run (release exists -> upload --clobber) left
it a draft, so the cask's DMG URL 404'd. GitHub is advisory (owner 2026-11-26):
a hang must end with the step's name and how to resume, never hold a ship. Each
step now goes through `divoom_net` (scripts/lib/release_net.sh, on goh's
lib/bounded_run.py), and a re-run publishes a draft it finds.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts" / "lib" / "release_net.sh"
GOH = os.environ.get("GOH_DIR", str(Path.home() / "Projects" / "gates_of_heck"))

FAKE_GH = """#!/bin/sh
echo "gh $*" >> "{log}"
case "$1 $2" in
  "release view") exit {view_rc} ;;
  "release create") sleep 60 ;;
esac
exit 0
"""


def _release(tmp_path: Path, view_rc: int) -> tuple[subprocess.CompletedProcess[str], list[str], float]:
    log = tmp_path / "gh.log"
    log.touch()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(FAKE_GH.format(log=log, view_rc=view_rc))
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", NO_COLOR="1", DIVOOM_RELEASE_UPLOAD_TIMEOUT="2")
    script = f'. "{GOH}/tui/lib.sh"; . "{LIB}"; divoom_github_release v9.9.9 dist/x.dmg o/r notes.md'
    t0 = time.monotonic()
    r = subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    return r, log.read_text().splitlines(), time.monotonic() - t0


def test_a_hung_create_ends_at_its_deadline_naming_the_step_and_the_resume(tmp_path: Path) -> None:
    r, _calls, took = _release(tmp_path, view_rc=1)
    assert r.returncode == 124, (r.returncode, r.stderr[-400:])
    assert took < 20, took
    assert "gh release create v9.9.9" in r.stderr, r.stderr
    assert "Resume:" in r.stderr and "release.sh" in r.stderr, r.stderr


def test_a_rerun_publishes_the_draft_it_finds(tmp_path: Path) -> None:
    r, calls, _ = _release(tmp_path, view_rc=0)
    assert r.returncode == 0, r.stderr[-400:]
    assert any(c.startswith("gh release upload v9.9.9 dist/x.dmg") and "--clobber" in c for c in calls), calls
    assert any(c.startswith("gh release edit v9.9.9") and "--draft=false" in c for c in calls), calls


_NET = re.compile(
    r"(^|[\s;(|&])"
    r"(gh\s+(?!auth\s+login)|git\s+(push|fetch|ls-remote)\b|[^\s]*tap_bump\.sh|[^\s]*loopctl\.py\S*\s+ci\b)"
)


def test_every_network_step_goes_through_the_deadline() -> None:
    bare = []
    kit = ("release.sh", "ship_release.sh", "lib/release_branch_gate.sh")
    for path in (ROOT / "scripts" / name for name in kit):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0] if not line.lstrip().startswith("#") else ""
            if "command -v" in code or not _NET.search(code):
                continue
            if "divoom_net" not in code:
                bare.append(f"{path.name}:{n}: {line.strip()}")
    assert not bare, "a network step with no deadline:\n" + "\n".join(bare)
