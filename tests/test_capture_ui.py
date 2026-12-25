"""The push's pictures of the page come from ``tools/capture_ui.py``, with no panel (DV.CAPTUREDECL).

Before it no file of the repo named ``GOH_CAPTURE``, so every push warned and a lane that wanted a
picture had only tools that read the running daemon. The command is judged here with the browser
faked: what it asks for, what it refuses, and that it reaches no daemon. One test draws the real set.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.browser import require_browser

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import camoufox_installed  # noqa: E402
import capture_ui  # noqa: E402

TABS = ["settings", "control-panel", "data-sources", "pixel-art", "display-wall", "routines", "device-settings"]
WHOLE_SET = {f"{tab}-{theme}.png" for tab in TABS for theme in ("light", "dark")}


def _declared() -> dict[str, str]:
    lines = (REPO / ".gatesrc").read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if line.startswith("GOH_CAPTURE"))
    return {name: value.strip("'\"") for name, value in pairs}


def test_the_push_is_told_of_the_command():
    """And of the box the real set is judged in below. That test runs in the browser step, whose
    scope leaves .gatesrc out, so it takes the box from the tool and this one compares them."""
    declared = _declared()
    assert declared.pop("GOH_CAPTURE_CONTENT", None), "the push would judge goh's default box"
    assert declared == {"GOH_CAPTURE": "python3 tools/capture_ui.py"}
    assert tuple(float(v) for v in _declared()["GOH_CAPTURE_CONTENT"].split(",")) == capture_ui.CONTENT


class _Page:
    """A page that answers every question with yes, and remembers what was pressed."""

    def __init__(self, browser, theme):
        self.browser, self.theme, self.shown, self.handlers = browser, theme, None, {}

    def on(self, event, handler):
        self.handlers[event] = handler

    async def add_init_script(self, _source):
        return None

    async def goto(self, url):
        self.browser.loaded.append(url)

    async def click(self, selector):
        tab = selector.split("data-tab='")[1].split("'")[0]
        if tab == self.browser.stuck:
            raise RuntimeError("the button is covered")
        if tab == self.browser.throws:
            self.handlers["pageerror"](RuntimeError("x is not a function"))
        self.shown = tab

    async def evaluate(self, script, *_args):
        if "__divoomToasts" in script:
            return [f"error toast: {self.browser.toast}"] if self.browser.toast else []
        return True

    async def screenshot(self, **how):
        assert how["animations"] == "disabled"
        return f"{self.shown} {self.theme}".encode()


class _Browser:
    """Stands for playwright, its firefox, the browser and a context: one object, one record."""

    def __init__(self):
        self.starts, self.contexts, self.loaded = 0, [], []
        self.stuck = self.throws = self.toast = None
        self.firefox = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def launch(self, **_options):
        self.starts += 1
        return self

    async def new_context(self, *, color_scheme, reduced_motion, **_kw):
        assert reduced_motion == "reduce"
        self.contexts.append(color_scheme)
        return self

    def set_default_timeout(self, _ms):
        return None

    async def new_page(self):
        return _Page(self, self.contexts[-1])

    async def close(self):
        return None


class _Reached(BaseException):
    """The command went outside itself."""


@pytest.fixture
def no_way_out(monkeypatch):
    """Every socket connect and every child process raises, and so does a look at the
    daemon's socket or the app's settings."""

    def reached(*args, **_kw):
        raise _Reached(repr(args))

    monkeypatch.setattr(socket.socket, "connect", reached)
    monkeypatch.setattr(socket.socket, "connect_ex", reached)
    monkeypatch.setattr(subprocess, "Popen", reached)
    monkeypatch.setattr(os, "posix_spawn", reached)
    real = Path.open

    def opened(path, *args, **kw):
        if ".config/divoom-control" in str(path) or str(path).endswith("divoom.sock"):
            reached(path)
        return real(path, *args, **kw)

    monkeypatch.setattr(Path, "open", opened)


@pytest.fixture
def faked(monkeypatch, no_way_out):
    """The pinned build is there, and playwright is a :class:`_Browser`."""
    pw = pytest.importorskip("playwright.async_api")
    pkgman = pytest.importorskip("camoufox.pkgman")
    from tests.support import browser

    monkeypatch.setattr(pkgman, "installed_verstr", camoufox_installed.pinned_build)
    monkeypatch.delenv("CAMOUFOX_EXPECTED_BUILD", raising=False)
    monkeypatch.setattr(browser, "launch_options_for", lambda **_kw: {})
    fake = _Browser()
    monkeypatch.setattr(pw, "async_playwright", lambda: fake)
    return fake


def _run(monkeypatch, out: Path) -> int:
    monkeypatch.setenv("GOH_CAPTURE_OUT", str(out))
    return capture_ui.main([])


def test_every_tab_is_drawn_light_and_dark_and_nothing_else_is_reached(monkeypatch, tmp_path, faked):
    assert _run(monkeypatch, tmp_path) == 0
    assert {p.name: p.read_text() for p in tmp_path.iterdir()} == {
        name: name.removesuffix(".png").rpartition("-")[0] + " " + name.removesuffix(".png").rpartition("-")[2]
        for name in WHOLE_SET
    }
    assert (faked.starts, faked.contexts) == (1, ["light", "dark"])
    assert set(faked.loaded) == {f"file://{capture_ui.INDEX_HTML}"}


def test_the_way_out_is_watched(no_way_out):
    """Each thing the test above says is not reached does raise when it is."""
    with pytest.raises(_Reached), socket.socket(socket.AF_UNIX) as s:
        s.connect("/tmp/divoom.sock")
    with pytest.raises(_Reached):
        subprocess.run(["divoomd"], check=False, stdin=subprocess.DEVNULL)  # raises before it starts
    with pytest.raises(_Reached):
        (Path.home() / ".config/divoom-control/config.ini").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("fault", "value", "said"),
    [
        ("stuck", "pixel-art", ["tab pixel-art, light", "the button is covered"]),
        ("throws", "routines", ["tab routines, light", "x is not a function"]),
        ("toast", "no answer", ["tab settings, light", "error toast: no answer"]),
    ],
)
def test_a_tab_that_fails_is_named_and_no_picture_is_left(monkeypatch, tmp_path, faked, capsys, fault, value, said):
    setattr(faked, fault, value)
    assert _run(monkeypatch, tmp_path) == 1
    printed = "".join(capsys.readouterr())
    assert [s for s in said if s not in printed] == [], printed
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("have", [None, "1.0-beta.1"])
def test_without_the_pinned_browser_it_is_red_with_the_install_command(monkeypatch, tmp_path, faked, capsys, have):
    monkeypatch.setattr(camoufox_installed, "installed_version", lambda: have)
    assert _run(monkeypatch, tmp_path) == 1
    assert camoufox_installed.install_command(camoufox_installed.pinned_spec()) in "".join(capsys.readouterr())
    assert faked.starts == 0


def test_the_seams_skip_is_a_red_exit_here(monkeypatch, tmp_path, faked, capsys):
    """``require_browser`` skips a test; a script that let that by would end without a verdict."""
    from tests.support import browser

    async def skipped(*_args, **_kw):
        pytest.skip("camoufox browser not downloaded")

    monkeypatch.setattr(browser, "launch", skipped)
    try:
        code = _run(monkeypatch, tmp_path)
    except pytest.skip.Exception:  # it would skip this test too, which reads green
        pytest.fail("the command let the seam's skip by")
    assert code == 1
    assert "camoufox browser not downloaded" in "".join(capsys.readouterr())


@pytest.mark.asyncio
async def test_the_real_set_is_whole_and_no_picture_is_blank(monkeypatch, tmp_path):
    """Judged as the push judges it: goh's own ink rule over the tab's own area."""
    require_browser()
    goh = Path(os.environ["GOH_DIR"])  # tests/conftest.py names it when nobody has
    if not (goh / "checks" / "_capture_ink.py").is_file():
        pytest.skip(f"no gates_of_heck at {goh}")
    monkeypatch.syspath_prepend(str(goh / "lib"))
    monkeypatch.syspath_prepend(str(goh / "checks"))
    import _capture_ink as ink

    drawn = await capture_ui.capture()
    assert set(drawn) == WHOLE_SET
    blank = []
    for name, png in drawn.items():
        (tmp_path / name).write_bytes(png)
        if ink.judge(str(tmp_path / name), capture_ui.CONTENT).blank:
            blank.append(name)
    assert blank == []
    same = [tab for tab in TABS if drawn[f"{tab}-light.png"] == drawn[f"{tab}-dark.png"]]
    assert same == [], "the theme changed nothing"
