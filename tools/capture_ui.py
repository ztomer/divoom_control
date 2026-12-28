#!/usr/bin/env python3
"""Pictures of the app's page: every tab, light and dark, with no panel and no screen (DV.CAPTUREDECL).

    GOH_CAPTURE_OUT=<dir> python3 tools/capture_ui.py      # what the push runs (.gatesrc, GOH_CAPTURE)
    python3 tools/capture_ui.py --out <dir>                # by hand

Writes ``<tab>-<theme>.png`` for every navigation entry of index.html. The page is the real one,
loaded from its file in the pinned headless browser. Everything it would ask the daemon is answered
by the suites' fake bridge (tests/support/web_ui_page.py) for the invented fleet below, so nothing
here starts divoomd, opens its socket or reads a setting of this machine. The browser is offline:
the page draws with the system's fonts, not the Google fonts the app loads.

Does the app WORK? That is scripts/gui_pov.py, against a real daemon. How does the owner's own bench
look? tools/render_bench.py, which reads the running one.

A tab that cannot be pressed, a script error, an error toast, or a browser that is missing or not
the pinned build is exit 1 and names it; no picture is written unless the whole set was drawn.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "tools")]

import camoufox_installed  # noqa: E402
from _tui import err, ok  # noqa: E402

INDEX_HTML = REPO / "divoom_gui" / "web_ui" / "index.html"
THEMES = ("light", "dark")
#: The window the app opens (divoom_gui/gui_main.py).
WINDOW = {"width": 1080, "height": 768}
#: The tab's own area of a picture (x0, y0, x1, y1), where the push looks for ink: .gatesrc says it
#: as GOH_CAPTURE_CONTENT, and tests/test_capture_ui.py holds the two equal.
CONTENT = (0.17, 0.30, 1.0, 0.95)
#: What one press or load may take before the set is given up: the push allows the whole run 300 s.
STEP_MS = 30_000

DESK, SHELF = "11111111-2222-3333-4444-555555555501", "LAN:192.0.2.64"
#: The invented fleet, in the words of the daemon's ``device_status`` (divoom_gui/panels.py).
PANELS = [
    {
        "mac": DESK,
        "connected": True,
        "selected": True,
        "model": "DitooPlus",
        "width": 16,
        "height": 16,
        "model_source": "name",
        "chassis": {"family": "ditoo", "w_mm": 90, "h_mm": 114, "screen_mm": 64},
        "features": {"speaker": True, "sd_card": True, "vj": True, "radio": False},
    },
    {
        "mac": SHELF,
        "connected": True,
        "selected": False,
        "model": "Pixoo64Wifi",
        "width": 64,
        "height": 64,
        "model_source": "name",
        "chassis": {"family": "pixoo64", "w_mm": 261, "h_mm": 261, "screen_mm": 210},
        "features": {"speaker": False, "sd_card": False, "vj": False, "radio": False},
        "wall_refusal": "a Wi-Fi panel cannot be a wall slot",
    },
]
NAMES = {DESK: "Desk Ditoo", SHELF: "Shelf Pixoo"}
OWNED = [{"address": p["mac"], "name": NAMES[p["mac"]], "kind": "clock", "state": "active"} for p in PANELS]
TOPOLOGY = {
    "rooms": ["Desk", "Shelf", "Wall"],
    "wall_linked": True,
    "devices": {DESK: {"x": 60, "y": 60, "room": "Desk"}, SHELF: {"x": 260, "y": 5, "room": "Shelf"}},
}
_FOUND = [{"address": DESK, "name": NAMES[DESK]}]
#: What the app keeps for its next start: the startup scan runs only when ``load_config`` answers.
_KEPT = {"email": "", "timeout": 10, "limit": 0, "slots": {}, "devices": _FOUND, "cloud_connected": False}
#: The monthly push's panels: a style of its own or none, on or off, and a long name.
_PUSHED_TO = [
    {"address": mac, "name": name, "selected": on, "gallery_style": style, "style_chosen": chosen}
    for mac, name, on, style, chosen in (
        (DESK, NAMES[DESK], True, 3, True),
        (SHELF, NAMES[SHELF], True, 18, False),
        ("C0:FF:EE:00:00:03", "Kitchen Pixoo Max by the window", False, 16, True),
        ("C0:FF:EE:00:00:04", "Attic Timebox", False, 18, False),
    )
]
_REPLIES = {
    "load_config": _KEPT,
    "scan_devices": _FOUND,
    "load_lan_devices": [{"ip": SHELF.removeprefix("LAN:"), "token_saved": True}],
    "store_notes": [],
    "get_sync_candidates": _PUSHED_TO,
    "get_tickers": ["BTC-USD", "AAPL"],
}
#: The bridge's answers, so that no tab is an empty state; ``tile`` stands for a picture of the app's.
API = f"""(() => {{
  const tile = hue => {{
    const c = Object.assign(document.createElement('canvas'), {{width: 16, height: 16}}), g = c.getContext('2d');
    for (let i = 0; i < 16; i++) {{
      g.fillStyle = `hsl(${{hue}} 80% ${{(i + (i >> 2)) % 2 ? 60 : 25}}%)`;
      g.fillRect(4 * (i % 4), 4 * (i >> 2), 4, 4);
    }}
    return c.toDataURL();
  }};
  const replies = {json.dumps(_REPLIES)}, names = {json.dumps(NAMES)}, api = {{}};
  for (const name of Object.keys(replies)) api[name] = () => JSON.stringify(replies[name]);
  return Object.assign(api, {{
    get_topology: () => ({{success: true, topology: {json.dumps(TOPOLOGY)}, screens: []}}),
    get_device_name: mac => names[mac],
    get_gallery_style: mac => replies.get_sync_candidates.find(c => c.address === mac)?.gallery_style ?? 18,
    get_hour_type: () => true, get_temp_unit: () => false, get_low_power: () => false, get_auto_power_off: () => 30,
    get_cached_gallery_files: () => JSON.stringify([20, 80, 140, 200, 260, 320].map((hue, i) =>
      ({{file_id: `art${{i}}`, name: `Picture ${{i + 1}}`, path: '', preview_url: tile(hue)}}))),
    get_system_stats_preview: () => JSON.stringify(
      {{ok: true, size: 16, stats: {{cpu: 12, mem: 48, battery: 90}}, preview: tile(120)}}),
    get_weather_preview: () => JSON.stringify(
      {{ok: true, size: 16, temperature_c: 21, location: 'Nowhere', preview: tile(200)}}),
    get_current_track_info: () => JSON.stringify(
      {{available: true, playing: true, is_playing: true, track: 'A song', artist: 'Nobody', preview: tile(300)}}),
  }});
}})()"""

#: The fleet is on the bench as the daemon describes it.
_FLEET = f"""() => window.SpatialRooms.isLoaded() && window.SpatialStage.getSelectedMac() === '{DESK}'
    && {json.dumps([DESK, SHELF])}.every(mac => window.panelPixels(mac))"""
#: The tab is the one shown, and every picture and font on it has arrived.
_SHOWN = """() => document.getElementById('%s').classList.contains('active')
    && document.fonts.status === 'loaded' && [...document.images].every(i => i.complete)"""
#: The overlay scroll bar fades out on a clock, so two runs differed in it alone.
_STILL = "* { scrollbar-width: none !important; }"
_ERROR_TOASTS = "() => window.__divoomToasts.filter(t => t.type === 'error').map(t => 'error toast: ' + t.message)"


class CaptureFailed(RuntimeError):
    """The set cannot be drawn; the message names what stopped it."""


class _Navigation(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tabs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        got = dict(attrs)
        if {"nav-btn", "appbar-gear"} & set((got.get("class") or "").split()) and got.get("data-tab"):
            self.tabs.append(got["data-tab"] or "")


def tabs() -> list[str]:
    """Every navigation entry of the page, as index.html lists them."""
    nav = _Navigation()
    nav.feed(INDEX_HTML.read_text(encoding="utf-8"))
    if not nav.tabs:
        raise CaptureFailed(f"{INDEX_HTML.name} has no navigation entry: nothing to draw")
    return nav.tabs


def check_browser() -> None:
    """The pinned build is the active one; never a download during a push."""
    want, have = camoufox_installed.expected_build(), camoufox_installed.installed_version()
    if have is None or (want and have != want):
        raise CaptureFailed(
            f"the pinned browser is camoufox {want or '(any)'}, this machine has {have or 'none'}; "
            f"install it: {camoufox_installed.install_command(camoufox_installed.pinned_spec())}"
        )


async def _open(page, raised: list[str]) -> None:
    """The page with the invented fleet on its bench, its startup over."""
    from tests.support.browser import add_init_js, eval_js, install_toast_recorder, wait_js
    from tests.support.browser_startup import wait_startup_scan
    from tests.support.web_ui_page import READY, bridge_js

    page.on("pageerror", lambda exc: raised.append(str(exc)))
    await add_init_js(page, bridge_js(API, PANELS))
    await install_toast_recorder(page)
    await page.goto(f"file://{INDEX_HTML}")
    await wait_js(page, READY, timeout=STEP_MS)
    await eval_js(
        page,
        """([devices, mac]) => { window.Divoom.onOwnedDevices({type: 'owned_devices', devices});
            window.Divoom.onSelection({type: 'selection', mac}); }""",
        [OWNED, DESK],
    )
    await wait_js(page, _FLEET, timeout=STEP_MS)
    await wait_startup_scan(page, timeout=STEP_MS)


async def _draw_theme(browser, theme: str) -> dict[str, bytes]:
    from tests.support.browser import eval_js, wait_js

    context = await browser.new_context(viewport=WINDOW, color_scheme=theme, reduced_motion="reduce")
    context.set_default_timeout(STEP_MS)
    raised: list[str] = []
    drawn = {}
    at = "the page"
    try:
        page = await context.new_page()
        await _open(page, raised)
        await wait_js(page, f"() => document.body.classList.contains('theme-{theme}')", timeout=STEP_MS)
        for tab in tabs():
            at = f"tab {tab}"
            await page.click(f".nav-btn[data-tab='{tab}'], .appbar-gear[data-tab='{tab}']")
            await wait_js(page, _SHOWN % tab, timeout=STEP_MS)
            drawn[f"{tab}-{theme}.png"] = await page.screenshot(animations="disabled", style=_STILL)
            raised += await eval_js(page, _ERROR_TOASTS)
            if raised:
                raise CaptureFailed("the page reported an error")
    except Exception as exc:
        raise CaptureFailed("; ".join([f"{at}, {theme}: {exc}", *raised])) from exc
    await context.close()
    return drawn


async def capture() -> dict[str, bytes]:
    """The whole set, by file name: one browser, one context a theme."""
    import pytest
    from playwright.async_api import async_playwright

    from tests.support.browser import launch

    async with async_playwright() as p:
        try:
            browser = await launch(p, opted_in=True, webgl=False)
        # The seam's "no browser" is pytest's Skipped, which is no Exception.
        except (Exception, pytest.skip.Exception) as exc:
            raise CaptureFailed(f"the browser did not start: {exc}") from exc
        try:
            drawn = {}
            for theme in THEMES:  # one after the other: drawn side by side, two runs differed
                drawn |= await _draw_theme(browser, theme)
            return drawn
        finally:
            await browser.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--out", default=os.environ.get("GOH_CAPTURE_OUT"), help="default: $GOH_CAPTURE_OUT")
    args = ap.parse_args(argv)
    if not args.out:
        ap.error("no folder to write to: set GOH_CAPTURE_OUT or pass --out")
    out = Path(args.out)
    try:
        check_browser()
        drawn = asyncio.run(capture())
    except (CaptureFailed, camoufox_installed.PinError) as exc:
        err(f"capture: {exc}")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for name, png in drawn.items():
        (out / name).write_bytes(png)
    ok(f"capture: {len(drawn)} pictures in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
