"""DV.SHIPINSTALL: `goh ship` ends with the new Divoom.app installed and running.

goh shipped 0.45.2 and left 0.45.1 installed, because `.gatesrc` declared a release kit and no
install step. `scripts/ship_install.sh` is that step: refresh the tap clone, refuse a cask that does
not declare HEAD's version, `brew upgrade --cask`, prove the installed bundle reports the version,
launch it when nothing of it runs.

SEAMS: DIVOOM_BREW is a stub brew that records its calls and, for `upgrade`, writes the bundle at
the version STUB_INSTALLS names; DIVOOM_TAP_DIR is a throwaway clone of a throwaway "tap" origin;
DIVOOM_APP a bundle under tmp; DIVOOM_OPEN a stub launcher. No real brew, tap or app is touched.

TEETH (each watched red): drop the version proof and the stale-upgrade row goes red; drop the cask
check and the stale-cask row goes red; drop the `git pull` and the refresh row goes red; delete the
.gatesrc line and the declaration row goes red.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.repo_template import RepoTemplate, git

REPO = Path(__file__).resolve().parents[1]
GOH = Path(os.environ.get("GOH_DIR") or Path.home() / "Projects" / "gates_of_heck")

PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>CFBundleShortVersionString</key><string>{v}</string></dict></plist>
"""
# The stubs are functions bash imports from the environment, so a stubbed call starts no process.
STUBS = {
    "BASH_FUNC_stub_brew%%": """() {
  echo "brew $*" >> "$STUB_LOG"
  case "$1" in
    list) [ -n "${STUB_LISTED:-}" ] ;;
    upgrade|install)
      local plist; plist=$(<"$STUB_PLIST")
      printf '%s\\n' "${plist//"{v}"/$STUB_INSTALLS}" > "$DIVOOM_APP/Contents/Info.plist" ;;
  esac
}""",
    "BASH_FUNC_stub_open%%": """() { echo "open $*" >> "$STUB_LOG"; }""",
}
# goh's tui/lib.sh finds the house Python as it loads (about ten processes) and prints in colour. The
# script takes three words from it; the refresh test runs on the real one, the others on these.
PLAIN_TUI = """info() { printf '%s\\n' "$1"; }
ok() { printf '%s\\n' "$1"; }
die() { printf '%s\\n' "$1" >&2; exit "${2:-1}"; }
"""
CASK = '  version "{v}"\n'


@pytest.fixture(scope="session")
def tap_template(tmp_path_factory: pytest.TempPathFactory) -> RepoTemplate:
    """A tap origin whose cask declares 1.0.0, its local clone, and the same origin after release.sh
    bumped the cask to 1.0.1 on GitHub (`tap-origin-bumped`)."""
    root = tmp_path_factory.mktemp("tap_template")
    origin, bumped = root / "tap-origin", root / "tap-origin-bumped"
    (origin / "Casks").mkdir(parents=True)
    git(origin, "init", "-q", "-b", "main")
    (origin / "Casks" / "divoom-control.rb").write_text(CASK.format(v="1.0.0"))
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "1.0.0")
    git(root, "clone", "-q", "-c", "maintenance.auto=false", str(origin), str(root / "tap"))
    shutil.copytree(origin, bumped)
    (bumped / "Casks" / "divoom-control.rb").write_text(CASK.format(v="1.0.1"))
    git(bumped, "commit", "-q", "-am", "1.0.1")
    return RepoTemplate(root)


@pytest.fixture
def box(tap_template: RepoTemplate, tmp_path: Path) -> Iterator[Path]:
    """A repo copy declaring 1.0.1, and this test's own copy of the tap origin and its clone."""
    tap_template.copy_to(tmp_path)
    work = tmp_path / "work"
    (work / "scripts").mkdir(parents=True)
    (work / "scripts" / "ship_install.sh").write_text((REPO / "scripts" / "ship_install.sh").read_text())
    (work / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.0.1"\n')
    (tmp_path / "goh" / "tui").mkdir(parents=True)
    (tmp_path / "goh" / "tui" / "lib.sh").write_text(PLAIN_TUI)
    (tmp_path / "plist.tmpl").write_text(PLIST)
    app = tmp_path / "Applications" / "Divoom.app" / "Contents"
    app.mkdir(parents=True)
    (app / "Info.plist").write_text(PLIST.format(v="1.0.0"))
    yield tmp_path
    tap_template.assert_untouched()


def bump_tap(box: Path) -> None:
    """What release.sh does on GitHub: the tap ORIGIN's cask moves; the local clone does not."""
    (box / "tap-origin").rename(box / "tap-origin-before")
    (box / "tap-origin-bumped").rename(box / "tap-origin")


def run(
    box: Path, *, installs: str = "1.0.1", listed: bool = True, goh: Path | None = None
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ, **STUBS, "GOH_DIR": str(goh or box / "goh"), "NO_COLOR": "1",
        "DIVOOM_BREW": "stub_brew", "DIVOOM_OPEN": "stub_open",
        "DIVOOM_TAP_DIR": str(box / "tap"), "DIVOOM_APP": str(box / "Applications" / "Divoom.app"),
        "STUB_LOG": str(box / "stub.log"), "STUB_PLIST": str(box / "plist.tmpl"),
        "STUB_INSTALLS": installs, "STUB_LISTED": "1" if listed else "",
    }  # fmt: skip
    return subprocess.run(["bash", "scripts/ship_install.sh"], cwd=box / "work", env=env, capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL, check=False)  # fmt: skip


def log(box: Path) -> list[str]:
    p = box / "stub.log"
    return p.read_text().splitlines() if p.exists() else []


def test_refreshes_the_tap_upgrades_proves_the_version_and_launches(box):
    bump_tap(box)
    r = run(box, goh=GOH)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = log(box)
    assert "brew upgrade --cask ztomer/tap/divoom-control" in calls
    assert any(c.startswith("open -g ") and c.endswith("Divoom.app") for c in calls), calls
    assert "1.0.1" in (box / "tap" / "Casks" / "divoom-control.rb").read_text()  # the clone was pulled


def test_a_cask_the_release_did_not_bump_installs_nothing(box):
    r = run(box)
    assert r.returncode != 0
    assert "not 1.0.1" in r.stdout + r.stderr
    assert not any(c.startswith(("brew upgrade", "brew install")) for c in log(box))


def test_an_upgrade_that_leaves_the_old_app_fails_the_ship(box):
    bump_tap(box)
    r = run(box, installs="1.0.0")
    assert r.returncode != 0
    assert "reports '1.0.0', not 1.0.1" in r.stdout + r.stderr
    assert not any(c.startswith("open ") for c in log(box))


def test_an_app_brew_does_not_know_is_installed_not_upgraded(box):
    bump_tap(box)
    r = run(box, listed=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "brew install --cask ztomer/tap/divoom-control" in log(box)


def test_gatesrc_declares_the_install_step_the_way_goh_reads_it():
    script = '. ./.gatesrc >/dev/null 2>&1; printf "%s" "$GOH_SHIP_INSTALL"'
    done = subprocess.run(["bash", "-c", script], cwd=REPO, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=True)  # fmt: skip
    assert done.stdout == "scripts/ship_install.sh"
