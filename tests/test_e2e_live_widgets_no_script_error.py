"""E2E -- the Live Widgets tab runs without one uncaught script error.

Replaces tests/test_live_widgets_diagnostic.py, a script that printed the page's
errors and "always passes" (DV.TESTBROWSERLIST). The page is opened, the tab is
chosen and every card is clicked, against answers of the shapes the bridge gives.
The run ends with an error of its own, so a listener that hears nothing is red
and every earlier error has arrived before the list is read.
"""

from pathlib import Path

import pytest

from tests.support.browser import add_init_js, eval_js, launch, require_browser, wait_js

INDEX_HTML = Path(__file__).parent.parent / "divoom_gui" / "web_ui" / "index.html"

PANEL = "f90d2cc9-420e-65f9-9e06-f9554470fced"

_MOCK_API = """
window.__calls = {};
window.__broken = false;  // ends a wait at the first error, which then names itself
window.addEventListener("error", () => { window.__broken = true; });
window.addEventListener("unhandledrejection", () => { window.__broken = true; });
const answers = {
    get_current_track_info: {track: "A Track", artist: "An Artist", source: "Spotify", preview: ""},
    get_tickers: ["BTC-USD"],
    get_ticker_preview: {ok: true, symbol: "BTC-USD", price: 1, change: 0, preview: ""},
    get_system_stats_preview: {ok: true, stats: {cpu: 42, mem: 61, battery: 88}, preview: ""},
    get_weather_preview: {ok: true, size: 16, preview: "", temperature_c: -3, weather: 8, location: "Oslo"},
    live_job_list: {success: true, jobs: []},
    store_notes: [],
};
window.pywebview = { api: new Proxy({}, { get: (_t, name) => (...args) => {
    window.__calls[name] = (window.__calls[name] || 0) + 1;
    if (name in answers) return Promise.resolve(JSON.stringify(answers[name]));
    return Promise.resolve(String(name).startsWith('get_') ? '{}' : true);
}})};
"""

END = "end of the run"


@pytest.mark.asyncio
async def test_the_live_widgets_tab_raises_no_script_error():
    require_browser()
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await launch(p)
        page = await browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            await add_init_js(page, _MOCK_API)
            await page.goto(f"file://{INDEX_HTML}")
            await wait_js(
                page, "() => !!window.DivoomState && !!window.Divoom?.onOwnedDevices && !!window.SpatialStage"
            )
            await eval_js(
                page,
                """(m) => {
                window.Divoom.onOwnedDevices({type: 'owned_devices', devices: [
                    {address: m, name: 'Pixoo-1', kind: 'clock', state: 'active'}]});
                window.Divoom.onSelection({type: 'selection', mac: m});
            }""",
                PANEL,
            )
            await page.click('.nav-btn[data-tab="data-sources"]')
            for name in ("get_system_stats_preview", "get_weather_preview", "get_ticker_preview", "live_job_list"):
                await wait_js(page, f"() => window.__broken || window.__calls.{name} > 0")

            cards = await eval_js(page, "() => [...document.querySelectorAll('[id^=widget-card-]')].map(c => c.id)")
            assert len(cards) >= 6, cards
            for card in cards:
                await page.click(f"#{card} h3")
            async with page.expect_event("pageerror", lambda exc: END in str(exc)):
                await eval_js(page, f"() => {{ setTimeout(() => {{ throw new Error('{END}'); }}, 0); }}")
            assert [e for e in errors if END not in e] == []
        finally:
            await browser.close()
