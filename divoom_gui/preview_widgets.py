"""Open the preview widgets the first time the app runs (DV.WIDGETFIRSTOPEN).

The preview widgets are a helper app of their own (`Contents/Helpers/Divoom
Preview Widgets.app`, widget/). The first time it runs it registers itself as
a login item (SpaceBarKit `LoginItem.launched`), so from then on it comes back
at every login -- but nothing ran it that first time: after an install no
widget appeared until someone found the helper inside the bundle and opened it
by hand (WG.5 lane report, 2026-11-30).

So the app opens it once, through LaunchServices like the menu-bar agent
(`divoom_client/helper_app.py`), and writes that down. It is never opened
again by the app: a user who quits the widgets, or turns their login item off,
is not overruled on every start. A widget app already running (found by its
bundle identifier, never a process name) counts as offered. A failed open
writes nothing, so the next start tries again.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

logger = logging.getLogger("divoom_gui")

BUNDLE_ID = "com.divoom.control.PreviewWidgets"
APP_NAME = "Divoom Preview Widgets.app"
OVERRIDE = "DIVOOM_PREVIEW_WIDGETS_APP"


def marker_file() -> Path:
    """Where "the widgets were offered" is written; resolved at call time."""
    return Path.home() / ".config" / "divoom-control" / "preview_widgets_offered"


def bundled_widgets(executable: str | None = None, environ: Mapping[str, str] | None = None) -> Path | None:
    """The widget helper app shipped beside this app's executable, or the one
    `DIVOOM_PREVIEW_WIDGETS_APP` names; None in a source tree."""
    env = os.environ if environ is None else environ
    named = env.get(OVERRIDE)
    if named:
        return Path(named) if Path(named).is_dir() else None
    exe = Path(executable or sys.executable)
    if exe.parent.name != "MacOS" or exe.parent.parent.name != "Contents":
        return None
    app = exe.parent.parent / "Helpers" / APP_NAME
    return app if app.is_dir() else None


def _running(bundle_id: str) -> bool:
    """Is an app with this bundle identifier running (any copy)?"""
    from AppKit import NSRunningApplication

    return len(NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id)) > 0


def _offered(marker: Path) -> None:
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("opened once by Divoom.app (DV.WIDGETFIRSTOPEN); delete to open again\n")


def open_preview_widgets_once(
    *,
    bundle: Path | None = None,
    marker: Path | None = None,
    opener: Callable[[Path, list[str], dict[str, str]], None] | None = None,
    running: Callable[[str], bool] = _running,
    platform: str = sys.platform,
) -> str:
    """Open the widget helper if it was never offered; never raises.

    Returns what happened, one word: `not_darwin`, `offered_before`,
    `no_bundle`, `running`, `opened` or `failed`.
    """
    if platform != "darwin":
        return "not_darwin"
    try:
        marker = marker or marker_file()
        if marker.exists():
            return "offered_before"
        bundle = bundle if bundle is not None else bundled_widgets()
        if bundle is None:
            return "no_bundle"
        if running(BUNDLE_ID):
            _offered(marker)
            return "running"
        if opener is None:
            from divoom_client.helper_app import open_helper as opener
        opener(bundle, [], dict(os.environ))
        _offered(marker)
        logger.info("Opened the preview widgets (%s) for the first time.", bundle.name)
        return "opened"
    # Best-effort, like the menu-bar agent: an open that fails (`open` refused or timed out, the
    # marker not writable, AppKit missing) is logged and never fails the GUI.
    except (OSError, subprocess.SubprocessError, ImportError) as e:
        logger.warning(f"Could not open the preview widgets: {e}")
        return "failed"
