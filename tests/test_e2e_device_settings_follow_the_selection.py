"""E2E -- the Device Settings pane and the active navigation entry are derived
from ONE state each (CLS.DEVICESETTINGSSTATE).

Two captures (DV.WEBUILIGHT, 2026-11-14) found the same shape: a view field
read from a source other than the state it claims to show.

* DV.DEVNAMEMISMATCH: Device Settings showed Tivoo-Max-light-3 while the
  selected panel was Timoo-light-4. The name input was filled only when the
  SETTINGS tab opened (a leftover from before R40 moved it into its own
  Device Settings pane) and never when the selection moved, so the pane kept
  whichever panel's name was read last.
* DV.SETTINGSACTIVE: with Settings open no navigation entry read as active.
  The gear's active state was colour only (tint, border colour, glow), so a
  greyscale or light-backdrop view lost where the user is.

The structural fix: the pane renders from `window.SelectedDevice` (mac and
name resolved from the one selection) on every show and every selection
change, and `activateTab` marks the active entry from the one tab state
(`aria-current="page"` on exactly the entry for the shown tab) with a cue
that is not colour.

Skipped if a browser isn't installed (runs with --run-browser).
"""

from pathlib import Path

import pytest

from tests.support.browser import MainWorldTimeout, add_init_js, eval_js, launch, require_browser, wait_js

WEB_UI = Path(__file__).parent.parent / "divoom_gui" / "web_ui"
INDEX_HTML = WEB_UI / "index.html"

A, B = "AA:00:00:00:00:01", "BB:00:00:00:00:02"
NAMES = {A: "Desk", B: "Kitchen"}

_MOCK_API = (
    """
window.__names = %NAMES%;
window.__api = {
  get_panels: () => JSON.stringify({ok: true, panels: [
    {mac: '%A%', connected: true, selected: false, model: 'DitooPlus', width: 16, height: 16,
     model_source: 'name'},
    {mac: '%B%', connected: true, selected: false, model: 'Pixoo64Wifi', width: 64, height: 64,
     model_source: 'name'}]}),
  get_panel_levels: (mac) => JSON.stringify({ok: true, mac, brightness: 50, volume: null}),
  get_device_name: (mac) => window.__names[mac],
};
window.pywebview = { api: new Proxy({}, { get: (_t, name) => (...args) => {
    if (typeof window.__api[name] === 'function') return Promise.resolve(window.__api[name](...args));
    return Promise.resolve(String(name).startsWith('get_') ? '{}' : true);
}})};
""".replace("%A%", A)
    .replace("%B%", B)
    .replace("%NAMES%", repr(NAMES))
)


async def _open(p, theme="dark"):
    browser = await launch(p)
    page = await browser.new_page(viewport={"width": 1280, "height": 900}, color_scheme=theme)
    await add_init_js(page, _MOCK_API)
    await page.goto(f"file://{INDEX_HTML}")
    await wait_js(
        page,
        "() => !!window.Divoom?.onOwnedDevices && !!window.SpatialStage"
        " && !!document.getElementById('device-name-input')",
    )
    # The fleet's own names differ from what each panel reports, so the test
    # tells a name the pane read from the panel from one it took elsewhere.
    await eval_js(
        page,
        """([a, b]) => window.Divoom.onOwnedDevices({type: 'owned_devices', devices: [
        {address: a, name: 'Desk', kind: 'clock', state: 'active'},
        {address: b, name: 'Kitchen', kind: 'clock', state: 'active'}]})""",
        [A, B],
    )
    return browser, page


async def _select(page, mac):
    await eval_js(page, "(m) => window.Divoom.onSelection({type: 'selection', mac: m})", mac)
    await wait_js(page, f"() => window.SpatialStage.getSelectedMac() === '{mac}'")


async def _tab(page, tab):
    await eval_js(
        page, "([t, s]) => [...document.querySelectorAll(s)].find(e => e.dataset.tab === t).click()", [tab, _NAV]
    )


async def _pane_shows(page, mac):
    want = NAMES[mac]
    try:
        await wait_js(page, f"() => document.getElementById('device-name-input').value === '{want}'")
    except MainWorldTimeout:
        got = await eval_js(page, "() => document.getElementById('device-name-input').value")
        pytest.fail(f"Device Settings shows {got!r} while {want!r} ({mac}) is selected")


@pytest.mark.asyncio
async def test_device_settings_shows_the_selected_panel_however_it_was_reached():
    require_browser()
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser, page = await _open(p)
        try:
            # The capture's path: Settings read A's name, the user selected B,
            # then opened Device Settings.
            await _select(page, A)
            await _tab(page, "settings")
            await _select(page, B)
            await _tab(page, "device-settings")
            await _pane_shows(page, B)
            # The selection moves while the pane is open.
            await _select(page, A)
            await _pane_shows(page, A)
            await _select(page, B)
            await _pane_shows(page, B)
        finally:
            await browser.close()


#: The navigation entries: the sidebar's buttons and the appbar's Settings gear.
_NAV = ".nav-btn[data-tab], .appbar-gear[data-tab]"

#: Computed properties that carry a state without colour (shape or weight).
_SHAPE = ("fontWeight", "outlineStyle", "outlineWidth", "borderTopWidth", "textDecorationLine")


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", ["light", "dark"])
async def test_exactly_the_shown_tabs_entry_reads_active_without_colour(theme):
    require_browser()
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser, page = await _open(p, theme)
        try:
            tabs = await eval_js(page, "(s) => [...document.querySelectorAll(s)].map(e => e.dataset.tab)", _NAV)
            assert "settings" in tabs and "device-settings" in tabs, tabs
            for tab in tabs:
                await _tab(page, tab)
                state = await eval_js(
                    page,
                    """([t, props, nav]) => {
                        const cur = [...document.querySelectorAll('[aria-current="page"]')].map(e => e.dataset.tab);
                        const el = [...document.querySelectorAll(nav)].find(e => e.dataset.tab === t);
                        el.style.transition = 'none';  // read end states, not a tween
                        const on = getComputedStyle(el);
                        const onV = props.map(k => on[k]);
                        el.classList.remove('active');
                        const off = getComputedStyle(el);
                        const offV = props.map(k => off[k]);
                        el.classList.add('active');
                        el.style.transition = '';
                        return {cur, shown: document.getElementById(t)?.classList.contains('active'),
                                differs: props.filter((k, i) => onV[i] !== offV[i])};
                    }""",
                    [tab, list(_SHAPE), _NAV],
                )
                assert state["cur"] == [tab], f"{tab}: aria-current on {state['cur']}"
                assert state["shown"], f"{tab}: its pane is not shown"
                assert state["differs"], f"{tab}: its active entry differs from inactive by colour only ({theme})"
        finally:
            await browser.close()
