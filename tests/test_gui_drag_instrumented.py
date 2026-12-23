"""The pywebview #1820 canary: does ``gui_main`` still see the bug it patches?

pywebview's cocoa ``BrowserView.move`` counts the screen's origin twice on a
multi-monitor desk, so ``gui_main`` replaces it while the bug is there. What the
replacement does is ``test_gui_main_startup_steps.py``; which part of the title
bar drags the window is ``test_e2e_page_layout.py``. How a real window moves can
only be seen on a real window.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _read_cocoa_browser_view_move_source():
    """Return the source text of pywebview's cocoa BrowserView.move,
    or None if the cocoa backend is not importable in this test
    environment (e.g. CI on Linux)."""
    try:
        import inspect

        from webview.platforms.cocoa import BrowserView

        return inspect.getsource(BrowserView.move)
    except ImportError, OSError, TypeError:
        return None


def test_pywebview_1820_detection_matches_source():
    """The _pywebview_1820_bug_present() helper in gui_main.py must
    agree with the actual source of pywebview's cocoa BrowserView.move.

    This is the canary for upstream self-deactivation: when pywebview
    ships the fix for #1820, the literal token
    `self.screen.origin.x + x` will no longer be in BrowserView.move's
    source, our detection will return False, and the monkey-patch
    will be skipped.

    If this test fails after a pywebview upgrade, it means the
    detection token in gui_main.py no longer matches the bug
    signature in the new pywebview source. Update the detection
    token to match the new bug pattern (or, ideally, confirm the
    bug is fixed and remove the monkey-patch entirely)."""
    cocoa_src = _read_cocoa_browser_view_move_source()
    if cocoa_src is None:
        import pytest

        pytest.skip("pywebview cocoa backend not importable in this env")

    # The exact bug token from issue #1820 (May 2026).
    BUG_TOKEN = "self.screen.origin.x + x"

    # What the source actually says.
    actual_bug_present = BUG_TOKEN in cocoa_src

    # What our detection helper says.
    sys.path.insert(0, str(REPO_ROOT))
    sys.path.insert(0, str(REPO_ROOT / "divoom_gui"))
    # Import the helper without triggering main()/webview.start().
    import importlib

    if "gui_main" in sys.modules:
        importlib.reload(sys.modules["gui_main"])
    from gui_main import _pywebview_1820_bug_present

    detected_bug_present = _pywebview_1820_bug_present()

    assert detected_bug_present == actual_bug_present, (
        f"Detection mismatch: helper says bug_present={detected_bug_present} "
        f"but the actual pywebview cocoa source has the bug token "
        f"{BUG_TOKEN!r} present={actual_bug_present}. "
        f"--- BrowserView.move source ---\n{cocoa_src}\n--- end source ---\n"
        f"This usually means pywebview upstream changed the bug "
        f"signature. If the fix has shipped, the monkey-patch will "
        f"auto-deactivate and you can delete the workaround from "
        f"gui_main.py entirely. If pywebview restructured the code "
        f"but kept the same bug, update the BUG_TOKEN in the "
        f"detection helper to match the new signature."
    )


def test_pywebview_1820_detection_simulates_upstream_fix():
    """Simulate pywebview shipping the #1820 fix and confirm the
    detection returns False (i.e. the monkey-patch would be
    skipped on a fixed pywebview). This is the self-deactivation
    contract.

    We monkey-patch webview.platforms.cocoa.BrowserView.move with
    the upstream-recommended fix shape, then call the detection
    helper. If the helper still returns True after the simulation,
    the detection token is too lenient and a real upstream fix
    would not auto-deactivate the patch."""
    try:
        from webview.platforms import cocoa as _cocoa
    except ImportError:
        import pytest

        pytest.skip("pywebview cocoa backend not importable in this env")

    # Upstream-recommended fix shape (per the bug description's
    # "Suggested fix" section): drop the `self.screen.origin.x` term.
    def _fixed_move(self, x, y):
        flipped_y = self.screen.size.height - y
        self.window.setFrameTopLeftPoint_(_cocoa.AppKit.NSPoint(x, self.screen.origin.y + flipped_y))

    original = _cocoa.BrowserView.move
    _cocoa.BrowserView.move = _fixed_move
    try:
        # Re-import the helper so it picks up the new source.
        sys.path.insert(0, str(REPO_ROOT))
        sys.path.insert(0, str(REPO_ROOT / "divoom_gui"))
        import importlib

        if "gui_main" in sys.modules:
            importlib.reload(sys.modules["gui_main"])
        from gui_main import _pywebview_1820_bug_present

        detected = _pywebview_1820_bug_present()
        assert detected is False, (
            "Detection still says the bug is present after simulating "
            "the upstream fix. The detection token is too lenient and "
            "the monkey-patch will not auto-deactivate when pywebview "
            "ships the real fix. Tighten the token in gui_main.py."
        )
    finally:
        _cocoa.BrowserView.move = original
