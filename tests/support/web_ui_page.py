"""The real page over a bridge that records every call, with one linked panel.

For suites that ask what a gesture sends or what the page looks like. A bridge
method not given in ``api`` answers ``'{}'`` to a ``get_*`` and
``{success: true}``, a display write's outcome, to anything else.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from tests.support import page_clock
from tests.support.browser import add_init_js, eval_js, install_toast_recorder, launch, require_browser, wait_js

INDEX_HTML = Path(__file__).resolve().parents[2] / "divoom_gui" / "web_ui" / "index.html"
PANEL = "E9:DITOO"
#: What the daemon says of ``PANEL`` (``get_panels``).
_FACTS = {
    "mac": PANEL,
    "connected": True,
    "selected": True,
    "model": "DitooPlus",
    "width": 16,
    "height": 16,
    "model_source": "name",
    "features": {"speaker": True},
}

_BRIDGE = """
window.__calls = [];
window.__api = { get_panels: () => JSON.stringify({ok: true, panels: %PANELS%}),
  get_panel_levels: mac => JSON.stringify({ok: true, mac, brightness: 50, volume: 7}) };
Object.assign(window.__api, %API%);
window.pywebview = { api: new Proxy({}, { get: (_t, name) => (...args) => {
    window.__calls.push([String(name), ...args]);
    if (typeof window.__api[name] === 'function') return Promise.resolve(window.__api[name](...args));
    return Promise.resolve(String(name).startsWith('get_') ? '{}' : {success: true});
}})};
"""


def bridge_js(api: str = "{}", panels: list[dict] | None = None) -> str:
    """The fake bridge, to add before the page loads: it answers for ``panels`` (``PANEL``
    alone unless given) and for the methods in ``api``, a JS object. ``tools/capture_ui.py``
    draws its pictures over the same one."""
    return _BRIDGE.replace("%PANELS%", json.dumps(panels or [_FACTS])).replace("%API%", api)


#: The page's scripts have run and its controls are there.
READY = (
    "() => !!window.Divoom?.onOwnedDevices && !!window.SpatialStage && !!window.ChannelSettings"
    " && !!document.getElementById('sync-time-btn')"
)


@contextlib.asynccontextmanager
async def open_page(api: str = "{}", *, viewport: tuple[int, int] = (1280, 900), held_ms: int = 0):
    """The page, loaded, with ``PANEL`` linked and selected. ``api`` is a JS
    object of bridge methods; ``held_ms`` puts its timers of that length or more in the
    test's hands (``page_clock.advance``)."""
    require_browser()
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await launch(p)
        try:
            page = await browser.new_page(viewport={"width": viewport[0], "height": viewport[1]})
            if held_ms:
                await page_clock.install(page, held_ms=held_ms)
            await add_init_js(page, bridge_js(api))
            await install_toast_recorder(page)
            await page.goto(f"file://{INDEX_HTML}")
            await wait_js(page, READY)
            await eval_js(
                page,
                """(mac) => { window.Divoom.onOwnedDevices({type: 'owned_devices', devices: [
                       {address: mac, name: 'Desk', kind: 'clock', state: 'active'}]});
                   window.Divoom.onSelection({type: 'selection', mac}); }""",
                PANEL,
            )
            await wait_js(page, f"() => window.SpatialStage.getSelectedMac() === '{PANEL}'")
            yield page
        finally:
            await browser.close()


async def calls(page, *names: str) -> list[list]:
    """Every recorded call to ``names``, in order: ``[name, arg, ...]``."""
    return [c for c in await eval_js(page, "() => window.__calls") if c[0] in names]


async def forget_calls(page) -> None:
    await eval_js(page, "() => { window.__calls.length = 0; }")


async def wait_calls(page, name: str, count: int) -> list[list]:
    """Wait for ``count`` calls to ``name``; returns them."""
    await wait_js(page, f"() => window.__calls.filter(c => c[0] === '{name}').length >= {count}")
    return await calls(page, name)
