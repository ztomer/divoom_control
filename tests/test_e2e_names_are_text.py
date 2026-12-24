"""A name chosen outside this app is shown letter for letter and never runs
(DV.NAMEASTEXT). An artwork's name is written by a stranger on Divoom's public
gallery, a panel's by whoever is in Bluetooth range, and the page holds the whole
app bridge. Playwright runs the real page: ``tests/support/web_ui_page.py`` opens it
(naming playwright here is what puts this file on the shared browser's event loop).
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.support.arrangement import answer_arrangement
from tests.support.browser import eval_js, wait_js, wait_toast
from tests.support.web_ui_page import PANEL, calls, open_page

#: Ends an attribute and a tag before it starts its own, so it bites in `alt="..."` too.
TAG = """'"><img src="no-such-picture" onerror="window.__ran = true">"""
#: Not markup, and still mangled by HTML (eaten) or by escaping twice (shown as `&amp;`).
PLAIN = """Tom & "Jerry" &amp; 'Spike' <3"""

_LISTS = """(() => { const N = %NAME%; return {
  fetch_gallery: () => JSON.stringify([{name: N, file_id: 'f1', likes: 3, preview_url: null}]),
  get_animated_preview: () => 'assets/pixoo.png',
  play_gallery_art: () => JSON.stringify({success: true}),
  get_my_playlists: () => [{PlayId: 42, Name: N, Count: 3}],
  get_photo_albums: () => [{ClockId: 7, ClockName: N}],
  get_aid_sleep_list: () => [{SleepId: 5, Name: N}],
  get_dial_types: () => [N],
  get_dial_list: () => [{ClockId: 9, Name: N}],
  get_store_clock_faces: () => [{clock_id: 3, name: N, category: N}],
  hot_update_preview: () => JSON.stringify({success: true, items: [{name: N, version: 2, file_id: 'h1'}]}),
  search_weather_city: () => [{CityName: N, Lat: 1, Lon: 2}],
}; })()"""

_ERRORS = """(() => { const N = %NAME%; const no = () => ({ok: false, error: N}); return {
  fetch_gallery: () => JSON.stringify({error: N}),
  get_my_playlists: no,
  hot_update_preview: () => JSON.stringify({success: false, error: N}),
  search_weather_city: no,
}; })()"""

#: A second picture that fails to load: its error event comes after those of any
#: picture a name put into the page, so what a handler did is on record by then.
_LATER_PICTURE_FAILS = """() => new Promise(done => { const i = new Image();
    i.addEventListener('error', () => done(true)); i.src = 'no-such-picture'; document.body.append(i); })"""

_READ = """(where) => Object.fromEntries(Object.entries(where).map(([k, [sel, attr]]) => {
    const el = document.querySelector(sel);
    return [k, el && (attr ? el.getAttribute(attr) : el.textContent)]; }))"""


async def _nothing_ran(page) -> None:
    await eval_js(page, _LATER_PICTURE_FAILS)
    assert not await eval_js(page, "() => window.__ran"), "a name ran as code"
    assert await eval_js(page, "() => document.querySelectorAll('[onerror]').length") == 0


async def _shown(page, where: dict[str, tuple[str, str | None]]) -> dict[str, str | None]:
    last = list(where.values())[-1][0]
    await wait_js(page, f"() => !!document.querySelector({json.dumps(last)})")
    return await eval_js(page, _READ, where)


async def _open_gallery(page) -> None:
    await page.click(".nav-btn[data-tab='pixel-art']")
    await page.click("[data-pixel-tab='pixel-gallery']")


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [TAG, PLAIN], ids=["tag", "plain"])
async def test_a_cloud_name_is_shown_letter_for_letter(name):
    async with open_page(_LISTS.replace("%NAME%", json.dumps(name))) as page:
        await _open_gallery(page)
        art = {"title": (".gallery-item h5", None), "alt": (".gallery-item-preview", "alt")}
        assert await _shown(page, art) == dict.fromkeys(art, name)

        await page.click(".gallery-item h5")
        toast = await wait_toast(page, "Pushed", transport="BLE")
        assert toast["rendered"]["text"] == f'Pushed "{name}" to screen BLE'

        await eval_js(
            page,
            """() => { window.loadPlaylists(); window.loadPhotoAlbums(); window.loadAidSleepList();
                       window.loadCloudClockTypes(); window.loadHotPreview();
                       const city = document.getElementById('weather-city-input');
                       city.value = 'x'; city.dispatchEvent(new Event('input')); }""",
        )
        lists = {
            "album": ("#cloud-photo-album-list .cloud-clock-name", None),
            "sound": ("#aid-sleep-list .cloud-clock-name", None),
            "face type": ("#cloud-clock-type-select option", None),
            "face type value": ("#cloud-clock-type-select option", "value"),
            "face": ("#cloud-clock-list .cloud-clock-name", None),
            "store face": ("#cloud-clock-store .clock-face-name", None),
            "store face title": ("#cloud-clock-store .clock-face-name", "title"),
            "hot alt": (".hot-preview-thumb", "alt"),
            "city value": (".weather-city-row", "data-name"),
            "city": (".weather-city-row", None),
        }
        assert await _shown(page, lists) == dict.fromkeys(lists, name)
        around = {
            "playlist": ("#cloud-playlist-list .cloud-clock-name", None),
            "store category": ("#cloud-clock-store .clock-face-meta .text-12", None),
            "hot title": (".hot-preview-item", "title"),
        }
        assert await _shown(page, around) == {
            "playlist": f"{name} (3 items)",
            "store category": f"{name} · id 3",
            "hot title": f"{name} (v2)",
        }
        await _nothing_ran(page)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [TAG, PLAIN], ids=["tag", "plain"])
async def test_a_panels_name_is_shown_letter_for_letter(name):
    async with open_page() as page:
        await answer_arrangement(page)
        await eval_js(
            page,
            """([mac, name]) => {
                window.__api.get_device_name = () => name;
                window.Divoom.onOwnedDevices({type: 'owned_devices', devices: [
                    {address: mac, name, kind: 'clock', state: 'active'}]});
                window.populateDeviceSelectors([{name, address: mac}]);
                window.SpatialRooms.addRoom(name);
                window.SpatialRooms.showRoomDevicesPopover(document.body, name, [], () => {}); }""",
            [PANEL, name],
        )
        await wait_js(page, "() => !['Desk', undefined].includes(document.querySelector('.spatial-node-name')?.title)")
        places = {
            "bench": (".spatial-node-name", None),
            "bench title": (".spatial-node-name", "title"),
            "chip": (".device-chip-name", None),
            "scan list": ("#device-list tr td", None),
        }
        shown = await _shown(page, places)
        assert {k: (v or "").strip() for k, v in shown.items()} == dict.fromkeys(places, name)
        around = {
            "ribbon": (".spatial-ribbon-chip", None),
            "room": (".stage-room-popover-header span", None),
        }
        shown = await _shown(page, around)
        assert shown["ribbon"].strip() == name
        assert shown["room"] == f"Devices in {name}"

        await eval_js(page, "([mac, name]) => window.connectDevice(name, mac)", [PANEL, name])
        toast = await wait_toast(page, "Connected to", transport="BLE")
        assert toast["rendered"]["text"] == f"Connected to {name}! BLE"

        # The wall's reply names the panel that refused, and why: once, not escaped twice.
        await eval_js(
            page,
            """([mac, why]) => window.DisplayWrite.report(
                {success: false, error: 'x', failed: {[mac]: why}}, {failed: 'Failed'})""",
            [PANEL, name],
        )
        toast = await wait_toast(page, "did not take", kind="error")
        assert toast["rendered"]["text"] == f"Failed: {name} did not take it ({name})."
        await _nothing_ran(page)


@pytest.mark.asyncio
async def test_an_error_text_is_shown_letter_for_letter():
    async with open_page(_ERRORS.replace("%NAME%", json.dumps(TAG))) as page:
        await _open_gallery(page)
        await wait_toast(page, TAG, kind="error")
        await eval_js(
            page,
            """() => { window.loadPlaylists(); window.loadHotPreview();
                       const city = document.getElementById('weather-city-input');
                       city.value = 'x'; city.dispatchEvent(new Event('input')); }""",
        )
        await wait_js(page, f"() => document.getElementById('weather-city-results').textContent === {json.dumps(TAG)}")
        assert (await _shown(page, {"gallery": ("#gallery-container .empty-list", None)}))["gallery"].strip() == TAG
        assert await _shown(page, {"hot": (".hot-preview-empty", None)}) == {"hot": TAG}

        _, style, size, *_ = (await calls(page, "fetch_gallery"))[-1]
        await eval_js(page, "([s, z, n]) => window.onGalleryFetchError(s, z, false, n)", [style, size, TAG])
        await wait_toast(page, f"Fetch failed: {TAG}", kind="error")
        assert await _shown(page, {"gallery": ("#gallery-container .empty-list", None)}) == {
            "gallery": f"Fetch failed: {TAG}"
        }
        await _nothing_ran(page)


@pytest.mark.asyncio
async def test_the_pages_policy_refuses_a_handler_a_name_brought_in():
    """The second lock: markup that does reach the page as HTML runs nothing. The bridge's
    own `new Function` (pywebview's js/api.js) and `eval` (its evaluate_js) still work."""
    async with open_page() as page:
        refused = await eval_js(
            page,
            """(name) => new Promise(done => {
                const seen = [];
                document.addEventListener('securitypolicyviolation', e => seen.push(e.effectiveDirective));
                const box = document.createElement('div');
                document.body.append(box);
                box.innerHTML = name;
                box.querySelector('img').addEventListener('error', () => setTimeout(() => done(seen), 0));
            })""",
            TAG,
        )
        assert not await eval_js(page, "() => window.__ran"), "the page ran an inline handler"
        assert any(d.startswith("script-src") for d in refused), refused
        assert await eval_js(page, "() => new Function('return 1 + 1')() + eval('1')") == 3


#: Every way a page opens a connection that `connect-src` governs, each tried once.
_CONNECT = """(at) => { window.__refused = [];
    document.addEventListener('securitypolicyviolation', e => window.__refused.push(e.effectiveDirective));
    fetch(`http://${at}/`).catch(() => {});
    try { const x = new XMLHttpRequest(); x.open('GET', `http://${at}/`); x.send(); } catch (e) { /* refused */ }
    try { new WebSocket(`ws://${at}/`); } catch (e) { /* refused */ }
    try { new EventSource(`http://${at}/`); } catch (e) { /* refused */ }
    navigator.sendBeacon(`http://${at}/`, 'x'); }"""


@pytest.mark.asyncio
async def test_the_pages_policy_allows_no_connection():
    """The page asks its host through pywebview's message handler and needs no request, so a
    script that got in could send nothing out. A test that wants a request changes the test
    (``tests/support/page_bridge.py``), never this policy."""
    reached: list[object] = []

    def took(_reader, writer) -> None:
        reached.append(writer.get_extra_info("peername"))
        writer.close()

    server = await asyncio.start_server(took, "127.0.0.1", 0)
    async with server, open_page() as page:
        policy = await eval_js(
            page, "() => document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]').content"
        )
        rules = {name: sources for name, *sources in (rule.split() for rule in policy.split(";") if rule.strip())}
        assert rules.get("connect-src", rules.get("default-src")) == ["'none'"], policy

        await eval_js(page, _CONNECT, f"127.0.0.1:{server.sockets[0].getsockname()[1]}")
        await wait_js(page, "() => window.__refused.length >= 5")
        assert await eval_js(page, "() => window.__refused") == ["connect-src"] * 5
        assert reached == []
