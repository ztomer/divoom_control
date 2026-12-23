"""The one deliberate gap of the Round 6 plan, guarded on the source text.

The layout and the controls that plan added are judged on the running page:
``test_e2e_page_layout.py``, ``test_e2e_page_wiring.py`` and
``test_e2e_panel_levels_per_panel.py``.
"""

from pathlib import Path

_GUI = Path(__file__).resolve().parents[1] / "divoom_gui"
INDEX_HTML = _GUI / "web_ui" / "index.html"
GUI_API_PY = _GUI / "gui_api.py"
APP_JS = "\n".join((_GUI / "web_ui" / name).read_text() for name in ("app_globals.js", "app_init.js", "panel_facts.js"))


def test_no_battery_badge_intentionally_not_implemented():
    """The user requested a battery badge in the appbar (planning
    doc §6.1 Phase 1). We intentionally did NOT implement it because
    divoom_lib has no device-battery protocol command — the only
    related commands are 0xB2/0xB3 (low-power auto-dim, not battery
    level). This test guards against someone adding a fake
    battery badge (e.g. showing the laptop's battery) without
    first finding a real device-battery command.

    If you want a device-battery indicator, you need to:
    1. Find a protocol command (possibly in Divoom Cloud over HTTPS).
    2. Implement it in divoom_lib.
    3. Add a GUI badge in index.html + handler in app.js.
    4. Add a get_battery() method in gui_api.py.
    5. Update this test to assert the new badge exists.
    """
    html = INDEX_HTML.read_text()
    assert "battery" not in html.lower(), (
        "Found 'battery' in index.html. The Round 6 plan called for a "
        "battery badge, but divoom_lib has no device-battery protocol "
        "command. Do not add a battery badge without first finding a "
        "real source for the device's battery level."
    )
    appjs = APP_JS
    assert "battery" not in appjs.lower(), (
        "Found 'battery' in app.js. See comment in test_no_battery_badge_intentionally_not_implemented."
    )
    api = GUI_API_PY.read_text()
    assert "get_battery" not in api, (
        "Found 'get_battery' in gui_api.py. See comment in test_no_battery_badge_intentionally_not_implemented."
    )
