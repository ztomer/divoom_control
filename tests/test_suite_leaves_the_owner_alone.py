"""The suite never reads or writes the user's own state (2026-11-01).

The owner's `~/.config/divoom-control/links.json` was rewritten to `links: [],
wall: null` at 02:04 by a pytest run: `test_cli_device_verbs.py` spawned a real
divoomd with the developer's HOME, the daemon read the owner's links list on
the way up, dropped its wall slots, and saved the result over the owner's file.
Every daemon a test spawned also logged into `/tmp/divoom_client.log`, the
installed app's daemon log. Per-file overrides (`DIVOOM_LINKS_PATH`, ...) had
to be remembered by each test for each file; `tests/conftest.py` now replaces
the one root they derive from. These tests hold it, at the class level: the
home the suite sees, the log a spawned daemon writes, and what a real daemon
spawned by a test actually touches.
"""

from __future__ import annotations

import os
import pwd
import subprocess as sp
import time
from pathlib import Path

from divoom_client.socket_path import scratch_socket_dir
from tests.support.daemon_binary import require_divoomd

REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
OWNER_STATE = REAL_HOME / ".config" / "divoom-control"


def _sees_the_owner(home: Path, real_home: Path) -> str | None:
    """Why a suite running under ``home`` would read or write the owner's state, or None.

    The owner's state is what the app derives from HOME: ``~/.config/divoom-control``.
    A throwaway home may sit anywhere that keeps it apart from that, including
    inside the real home: goh gives a lane's shell a TMPDIR in the item's scratch,
    ``~/.local/state/loop/scratch/<ITEM>/tmp`` (GOH.OWNEDDEBRIS), and a home there
    shares no path with the owner's state. What may not happen: the home IS the
    real home or contains it, the home lies inside the owner's state, or the
    home's own state directory resolves (through a link) into the owner's.
    """
    home, real = home.resolve(), real_home.resolve()
    owner = (real / ".config" / "divoom-control").resolve()
    if home == real or real.is_relative_to(home):
        return f"the suite's home {home} is or contains the user's home {real}"
    if home.is_relative_to(owner):
        return f"the suite's home {home} lies inside the owner's state {owner}"
    state = (home / ".config" / "divoom-control").resolve()
    if state.is_relative_to(owner) or owner.is_relative_to(state):
        return f"the suite's state {state} reaches the owner's state {owner}"
    return None


def test_the_suite_does_not_see_the_users_home():
    import tempfile

    from tests.support import browser_reaper

    home = Path.home()
    assert _sees_the_owner(home, REAL_HOME) is None, _sees_the_owner(home, REAL_HOME)
    # And the home is this run's own throwaway directory, under the run's temp root.
    assert home.resolve().parent == Path(tempfile.gettempdir()).resolve(), home
    assert home.name.startswith(browser_reaper.HOME_PREFIX), home


def test_a_worker_shares_its_home_with_no_other():
    """One daemon at a time keeps a home's panel record (DV.PANELREGISTRY): with one home for
    all workers, a daemon in one could not write down its panels while another's ran."""
    from tests.support import browser_reaper

    owner = (Path.home() / browser_reaper.OWNER_FILE).read_text().splitlines()[0]
    assert owner == str(os.getpid())


def test_the_owner_check_refuses_every_way_in(tmp_path):
    """The check above, on planted homes: each way into the owner's state is named,
    and a home in a lane's scratch under the real home is not."""
    real = tmp_path / "Users" / "owner"
    owner = real / ".config" / "divoom-control"
    owner.mkdir(parents=True)
    linked = tmp_path / "linked-home"
    (linked / ".config").mkdir(parents=True)
    (linked / ".config" / "divoom-control").symlink_to(owner)
    assert "is or contains" in _sees_the_owner(real, real)
    assert "is or contains" in _sees_the_owner(tmp_path / "Users", real)
    assert "inside the owner's state" in _sees_the_owner(owner / "tmp" / "divoom-test-home-x", real)
    assert "reaches the owner's state" in _sees_the_owner(linked, real)
    lane = real / ".local" / "state" / "loop" / "scratch" / "X.Y" / "tmp" / "divoom-test-home-x"
    assert _sees_the_owner(lane, real) is None
    assert _sees_the_owner(tmp_path / "T" / "divoom-test-home-x", real) is None


def test_a_spawned_daemon_does_not_log_into_the_apps_log():
    log = os.environ.get("DIVOOM_DAEMON_LOG", "/tmp/divoom_client.log")
    assert Path(log).resolve() != Path("/tmp/divoom_client.log").resolve(), log
    assert str(Path(log).resolve()).startswith(str(Path.home().resolve())), log


def _mtimes(root: Path) -> dict[str, int]:
    if not root.is_dir():
        return {}
    return {p.name: p.stat().st_mtime_ns for p in root.iterdir() if p.is_file()}


def test_a_daemon_a_test_spawns_writes_only_the_tests_home():
    """A real divoomd, spawned the way every daemon-backed test spawns it, is
    asked to save a layout: the file appears under the suite's home, and the
    owner's state directory is not written."""
    from divoom_client.daemon_client import DaemonClient, daemon_alive, spawn_daemon

    require_divoomd()
    before = _mtimes(OWNER_STATE)
    sock = os.path.join(scratch_socket_dir("divoom-own-"), "d.sock")
    handle = spawn_daemon(sock)
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not daemon_alive(sock):
            time.sleep(0.1)
        assert daemon_alive(sock), f"the daemon never bound {sock}"
        reply = DaemonClient(sock).send_command("set_topology", {"topology": {"rooms": ["Isolation-probe"]}})
        assert reply.get("success") is True, reply
        written = Path.home() / ".config" / "divoom-control" / "topology.json"
        assert written.is_file() and "Isolation-probe" in written.read_text(), written
    finally:
        if isinstance(handle, sp.Popen):
            handle.terminate()
            handle.wait(timeout=10)
        else:
            try:
                os.kill(handle, 15)
                os.waitpid(handle, 0)
            except ProcessLookupError, ChildProcessError:
                pass
    after = _mtimes(OWNER_STATE)
    changed = sorted(k for k in after if before.get(k) != after[k])
    # The installed app's own daemon may write its files while this runs; the
    # layout file is the one this test asked a daemon to write.
    assert "topology.json" not in changed, f"the owner's layout was rewritten: {changed}"
