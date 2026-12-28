"""E2E -- Device Settings shows what the panel said, never a template default
(DV.DEVICESETTINGSVALUES).

The pane showed 12-hour, Celsius, Normal, 0 minutes, 0 degrees and "not
mirrored" for every panel: those values were written into the template and
nothing read the panel. A click lit its pill before the panel had answered, so
a set that failed also read as done.

The rule these pin: a control shows a value only after the panel reported it
or acknowledged a set of it. Until then nothing is lit and the row says so in
words.

Skipped if a browser isn't installed (runs with --run-browser).
"""

from pathlib import Path

import pytest

from tests.support.browser import add_init_js, eval_js, launch, require_browser, wait_js

INDEX_HTML = Path(__file__).parent.parent / "divoom_gui" / "web_ui" / "index.html"

A, B = "AA:00:00:00:00:01", "BB:00:00:00:00:02"

UNREAD = "Not read from this panel"

#: What the fake panels report. A getter answers `null` for a value the panel
#: did not give, which is what the bridge answers then. `__sets` decides each
#: write: true (acknowledged), false (failed), or "hold" (answered later, by
#: `__release`).
_MOCK_API = """
window.__panel = {
  '%A%': {hour: true, tempf: true, low: true, off: 45},
  '%B%': {hour: null, tempf: null, low: null, off: null},
};
window.__sets = true;
window.__held = [];
window.__calls = [];
const outcome = (ok) => (ok ? {success: true} : {success: false, error: 'no answer'});
const write = (m) => (mac, v) => {
    window.__calls.push([m, mac, v]);
    if (window.__sets !== 'hold') return outcome(window.__sets);
    return new Promise(done => window.__held.push(done));
};
window.__release = (ok) => window.__held.shift()(outcome(ok));
window.__api = {
  get_panels: () => JSON.stringify({ok: true, panels: [
    {mac: '%A%', connected: true, selected: false, model: 'DitooPlus', width: 16, height: 16, model_source: 'name'},
    {mac: '%B%', connected: true, selected: false, model: 'Ditoo', width: 16, height: 16, model_source: 'name'}]}),
  get_panel_levels: (mac) => JSON.stringify({ok: true, mac, brightness: 50, volume: null}),
  get_device_name: (mac) => mac === '%A%' ? 'Desk' : 'Kitchen',
  get_hour_type: (mac) => window.__panel[mac].hour,
  get_temp_unit: (mac) => window.__panel[mac].tempf,
  get_low_power: (mac) => window.__panel[mac].low,
  get_auto_power_off: (mac) => window.__panel[mac].off,
  set_hour_type: write('set_hour_type'), set_temp_unit: write('set_temp_unit'),
  set_low_power: write('set_low_power'), set_auto_power_off: write('set_auto_power_off'),
  set_screen_dir: write('set_screen_dir'), set_screen_mirror: write('set_screen_mirror'),
  factory_reset: write('factory_reset'),
};
window.pywebview = { api: new Proxy({}, { get: (_t, name) => (...args) => {
    if (typeof window.__api[name] === 'function') return Promise.resolve(window.__api[name](...args));
    return Promise.resolve(String(name).startsWith('get_') ? '{}' : true);
}})};
window.confirm = () => true;
window.prompt = () => 'RESET';
""".replace("%A%", A).replace("%B%", B)

#: Everything a user reads off the pane: per row, the lit choice (or None) and
#: the words under the label.
_STATE = """() => {
    const lit = (id) => [...document.querySelectorAll('#' + id + ' .tab-btn.active')].map(b => b.textContent.trim());
    const note = (id) => document.getElementById(id).closest('.ds-row').querySelector('.ds-note')?.textContent ?? null;
    const m = document.getElementById('screen-mirror-toggle');
    const row = (id, value) => [value, note(id)];
    return {
        clock: row('hour24-seg', lit('hour24-seg')),
        temp: row('tempf-seg', lit('tempf-seg')),
        power: row('lowpower-seg', lit('lowpower-seg')),
        off: row('auto-off-min', document.getElementById('auto-off-min').value),
        dir: row('screen-dir-tabs', lit('screen-dir-tabs')),
        mirror: row('screen-mirror-toggle', m.indeterminate ? 'unread' : m.checked),
    };
}"""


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
    await eval_js(
        page,
        """([a, b]) => window.Divoom.onOwnedDevices({type: 'owned_devices', devices: [
        {address: a, name: 'Desk', kind: 'clock', state: 'active'},
        {address: b, name: 'Kitchen', kind: 'clock', state: 'active'}]})""",
        [A, B],
    )
    return browser, page


async def _show(page, mac):
    """Open Device Settings on `mac` and wait until every read has ended."""
    await eval_js(page, "(m) => window.Divoom.onSelection({type: 'selection', mac: m})", mac)
    await wait_js(page, f"() => window.SpatialStage.getSelectedMac() === '{mac}'")
    await eval_js(
        page,
        "() => [...document.querySelectorAll('[data-tab]')].find(e => e.dataset.tab === 'device-settings').click()",
    )
    await _settled(page, mac)


async def _settled(page, mac):
    """The pane shows `mac` and no row is reading or saving."""
    await wait_js(
        page,
        f"() => document.getElementById('device-settings').dataset.mac === '{mac}'"
        " && ![...document.querySelectorAll('#device-settings .ds-note')]"
        ".some(n => /^(Reading|Saving)/.test(n.textContent))",
    )


async def _click(page, selector):
    await eval_js(page, "(s) => document.querySelector(s).click()", selector)


@pytest.fixture
def browser_page():
    """`run(body)`: open the page, hand it to `body`, close the browser."""
    require_browser()
    from playwright.async_api import async_playwright

    async def run(body, **kw):
        async with async_playwright() as p:
            browser, page = await _open(p, **kw)
            try:
                await body(page)
            finally:
                await browser.close()

    return run


@pytest.mark.asyncio
async def test_the_pane_shows_what_the_panel_reports(browser_page):
    async def body(page):
        await _show(page, A)
        got = await eval_js(page, _STATE)
        assert got["clock"] == [["24-hour"], ""], got
        assert got["temp"] == [["Fahrenheit"], ""], got
        assert got["power"] == [["Low power"], ""], got
        assert got["off"] == ["45", ""], got

    await browser_page(body)


@pytest.mark.asyncio
async def test_a_value_the_panel_did_not_give_is_said_to_be_unread(browser_page):
    async def body(page):
        await _show(page, B)
        got = await eval_js(page, _STATE)
        assert got == {
            "clock": [[], UNREAD],
            "temp": [[], UNREAD],
            "power": [[], UNREAD],
            "off": ["", UNREAD],
            "dir": [[], UNREAD],
            "mirror": ["unread", UNREAD],
        }
        # An empty field is not "0 minutes": saving it must not turn it off.
        await _click(page, "#auto-off-save")
        assert await eval_js(page, "() => window.__calls") == []

    await browser_page(body)


@pytest.mark.asyncio
async def test_one_panels_values_are_never_shown_for_another(browser_page):
    async def body(page):
        await _show(page, A)
        await _show(page, B)
        got = await eval_js(page, _STATE)
        assert got["clock"] == [[], UNREAD] and got["off"] == ["", UNREAD], got
        await _show(page, A)
        got = await eval_js(page, _STATE)
        assert got["clock"] == [["24-hour"], ""] and got["off"] == ["45", ""], got

    await browser_page(body)


@pytest.mark.asyncio
async def test_a_failed_set_goes_back_to_the_value_read(browser_page):
    async def body(page):
        await _show(page, A)
        await eval_js(page, "() => { window.__sets = false; }")
        for selector in (
            '#hour24-seg [data-val="0"]',
            '#tempf-seg [data-val="0"]',
            '#lowpower-seg [data-val="0"]',
            '#screen-dir-tabs [data-dir="2"]',
            "#screen-mirror-toggle",
        ):
            await _click(page, selector)
        await eval_js(page, "() => { document.getElementById('auto-off-min').value = '10'; }")
        await _click(page, "#auto-off-save")
        await _settled(page, A)
        assert len(await eval_js(page, "() => window.__calls")) == 6
        assert await eval_js(page, _STATE) == {
            "clock": [["24-hour"], ""],
            "temp": [["Fahrenheit"], ""],
            "power": [["Low power"], ""],
            "off": ["45", ""],
            "dir": [[], UNREAD],
            "mirror": ["unread", UNREAD],
        }

    await browser_page(body)


@pytest.mark.asyncio
async def test_a_set_lights_its_choice_when_the_panel_acknowledges_it(browser_page):
    async def body(page):
        await _show(page, B)
        await eval_js(page, "() => { window.__sets = 'hold'; }")
        await _click(page, '#hour24-seg [data-val="1"]')
        await wait_js(page, "() => window.__held.length === 1")
        got = await eval_js(page, _STATE)
        assert got["clock"][0] == [] and got["clock"][1].startswith("Saving"), got
        await eval_js(page, "() => window.__release(true)")
        await _settled(page, B)
        assert (await eval_js(page, _STATE))["clock"] == [["24-hour"], ""]

        await eval_js(page, "() => { window.__sets = true; }")
        await _click(page, '#screen-dir-tabs [data-dir="2"]')
        await _click(page, "#screen-mirror-toggle")
        await _settled(page, B)
        got = await eval_js(page, _STATE)
        assert got["dir"] == [["180°"], ""] and got["mirror"] == [True, ""], got

        # Shown again, this panel still answers no read: the value is the one
        # this app set, and the row says that is where it comes from.
        await _show(page, A)
        await _show(page, B)
        got = await eval_js(page, _STATE)
        assert got["clock"] == [["24-hour"], "Last set here, not read back"], got
        assert got["temp"] == [[], UNREAD], got

        # A factory reset wipes what was set.
        await _click(page, "#factory-reset-btn")
        await wait_js(page, "() => !document.querySelector('#hour24-seg .active')")
        await _settled(page, B)
        got = await eval_js(page, _STATE)
        assert got["clock"] == [[], UNREAD] and got["dir"] == [[], UNREAD], got

    await browser_page(body)


@pytest.mark.asyncio
async def test_the_last_of_two_quick_sets_wins_whatever_order_they_answer_in(browser_page):
    async def body(page):
        await _show(page, A)
        await eval_js(page, "() => { window.__sets = 'hold'; }")
        await _click(page, '#hour24-seg [data-val="0"]')
        await _click(page, '#hour24-seg [data-val="1"]')
        await wait_js(page, "() => window.__held.length === 2")
        # The second click's reply comes first.
        await eval_js(page, "() => { window.__held.pop()({success: true}); }")
        await eval_js(page, "() => window.__release(true)")
        await _settled(page, A)
        assert (await eval_js(page, _STATE))["clock"] == [["24-hour"], ""]

    await browser_page(body)


@pytest.mark.asyncio
async def test_a_read_never_replaces_the_minutes_being_typed(browser_page):
    async def body(page):
        await _show(page, B)
        await eval_js(
            page,
            f"""() => {{
                window.__api.get_auto_power_off = () => new Promise(done => {{ window.__answer = done; }});
                window.dispatchEvent(new CustomEvent('divoom:selection-changed', {{detail: {{mac: '{B}'}}}}));
            }}""",
        )
        await wait_js(page, "() => !!window.__answer")
        await eval_js(
            page,
            "() => { const i = document.getElementById('auto-off-min'); i.value = '20';"
            " i.dispatchEvent(new Event('input', {bubbles: true})); window.__answer(60); }",
        )
        await _settled(page, B)
        assert (await eval_js(page, _STATE))["off"][0] == "20"

    await browser_page(body)
