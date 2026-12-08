"""DV.WIDGETFIRSTOPEN: a fresh install shows the preview widgets with no manual launch.

The widget helper registers itself as a login item the first time it runs
(SpaceBarKit LoginItem.launched), but nothing ran it that first time. The app
opens it once, through LaunchServices, and never again after that: a user who
quits it later is not overruled on every start.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from divoom_gui import preview_widgets as pw


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    app = tmp_path / "Divoom.app" / "Contents" / "Helpers" / "Divoom Preview Widgets.app"
    app.mkdir(parents=True)
    (tmp_path / "Divoom.app" / "Contents" / "MacOS").mkdir()
    return app


class Opener:
    def __init__(self, fail: bool = False):
        self.opened: list[Path] = []
        self.fail = fail

    def __call__(self, app: Path, args: list[str], env: dict[str, str]) -> None:
        if self.fail:
            raise OSError("open failed (1): no such app")
        self.opened.append(app)


def _open(bundle: Path, marker: Path, opener: Opener, running: bool = False) -> str:
    return pw.open_preview_widgets_once(
        bundle=bundle, marker=marker, opener=opener, running=lambda _bid: running, platform="darwin"
    )


def test_the_first_launch_opens_the_widgets_and_a_second_does_not(bundle: Path, tmp_path: Path):
    marker = tmp_path / "cfg" / "preview_widgets_offered"
    opener = Opener()
    assert _open(bundle, marker, opener) == "opened"
    assert opener.opened == [bundle]
    assert marker.exists()
    assert _open(bundle, marker, opener) == "offered_before"
    assert opener.opened == [bundle], "opened once, never again"


def test_a_running_widget_app_is_not_opened_again_and_counts_as_offered(bundle: Path, tmp_path: Path):
    marker = tmp_path / "preview_widgets_offered"
    opener = Opener()
    assert _open(bundle, marker, opener, running=True) == "running"
    assert opener.opened == []
    assert marker.exists()


def test_a_failed_open_is_retried_on_the_next_launch(bundle: Path, tmp_path: Path):
    marker = tmp_path / "preview_widgets_offered"
    assert _open(bundle, marker, Opener(fail=True)) == "failed"
    assert not marker.exists()
    opener = Opener()
    assert _open(bundle, marker, opener) == "opened"
    assert opener.opened == [bundle]


def test_no_bundled_widget_app_opens_nothing_and_offers_nothing(tmp_path: Path):
    marker = tmp_path / "preview_widgets_offered"
    opener = Opener()
    assert _open(None, marker, opener) == "no_bundle"
    assert opener.opened == [] and not marker.exists()


def test_only_macos_opens_it(bundle: Path, tmp_path: Path):
    opener = Opener()
    got = pw.open_preview_widgets_once(
        bundle=bundle, marker=tmp_path / "m", opener=opener, running=lambda _b: False, platform="linux"
    )
    assert got == "not_darwin" and opener.opened == []


def test_the_helper_is_found_beside_the_app_executable(bundle: Path):
    exe = bundle.parents[1] / "MacOS" / "Divoom"
    assert pw.bundled_widgets(str(exe), environ={}) == bundle
    assert pw.bundled_widgets("/usr/bin/python3", environ={}) is None
    assert pw.bundled_widgets("/usr/bin/python3", environ={"DIVOOM_PREVIEW_WIDGETS_APP": str(bundle)}) == bundle


def test_the_marker_lives_in_the_config_dir_resolved_at_call_time(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert pw.marker_file() == tmp_path / ".config" / "divoom-control" / "preview_widgets_offered"


def test_the_app_start_opens_the_widgets(monkeypatch):
    """gui_main's start path calls it (a module nobody calls opens nothing)."""
    import inspect

    from divoom_gui import gui_main

    assert "open_preview_widgets_once(" in inspect.getsource(gui_main)
