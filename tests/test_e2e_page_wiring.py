"""What a gesture on the page sends, for the controls no other browser suite
drives: the community gallery, the weather poll, the notification mirror card,
the auto-sync schedule, the score reset, and the ambient and brightness
controls. Per-panel writes are in ``test_e2e_device_actions_per_panel.py``.
Playwright runs the real page: ``tests/support/web_ui_page.py`` opens it (naming
playwright here is what puts this file on the shared browser's event loop).
"""

from __future__ import annotations

import json

import pytest

from tests.support import page_clock
from tests.support.browser import eval_js, wait_js, wait_toast
from tests.support.web_ui_page import PANEL, calls, forget_calls, open_page, wait_calls

_QUARTER_HOUR_MS = 15 * 60 * 1000

_MIRROR = """{
  __mirror: null,
  get_notification_listener_status: () => window.__mirror = window.__mirror || {platform_supported: true,
    running: false, error: null, db_path: '/db', counters: {seen: 4, routed: 2, dropped: 1},
    rules: [{match: 'mail', type: 7}], routing_path: '/routing.json'},
  start_notification_listener: () => { window.__mirror.running = true; return {ok: true, running: true}; },
  stop_notification_listener: () => { window.__mirror.running = false; return {ok: true, running: false}; },
  save_notification_routing: text => text.includes('broken')
    ? {ok: false, error: 'not a rule list'} : {ok: true, rules: JSON.parse(text)},
}"""


async def _tab(page, name: str) -> None:
    await page.click(f".nav-btn[data-tab='{name}']")


@pytest.mark.asyncio
async def test_the_gallery_loads_when_it_is_opened_and_when_the_style_changes():
    async with open_page(held_ms=1000) as page:
        await _tab(page, "pixel-art")
        assert await calls(page, "fetch_gallery") == [], "another sub-tab is open: nothing to load yet"

        await page.click("[data-pixel-tab='pixel-gallery']")
        await wait_calls(page, "fetch_gallery", 1)

        await _tab(page, "routines")
        await forget_calls(page)
        await _tab(page, "pixel-art")
        await wait_calls(page, "fetch_gallery", 1)

        await forget_calls(page)
        style = await eval_js(
            page,
            """() => { const b = document.querySelector('#gallery-classify-tabs .cat-btn:not(.active)');
                       b.click(); return parseInt(b.dataset.style); }""",
        )
        fetched = await wait_calls(page, "fetch_gallery", 1)
        assert fetched[0][1] == style, f"the style just picked is the one fetched: {fetched}"
        assert style == 0, "the first style not picked yet is New, whose number is 0"
        assert await calls(page, "set_gallery_style") == [["set_gallery_style", PANEL, style]]


@pytest.mark.asyncio
async def test_the_weather_is_read_again_every_15_minutes_until_the_tab_is_left():
    # The reads a quarter hour brings, counted in one step so that a read some
    # earlier gesture is still making cannot be taken for one of them.
    quarter_hour = """(ms) => { const reads = () => window.__calls.filter(c => c[0] === 'get_weather_preview').length;
        const before = reads(); window.__advance(ms); return reads() - before; }"""
    async with open_page(held_ms=1000) as page:
        await page_clock.advance(page, 5000)  # the page's own start-up reads
        await _tab(page, "data-sources")
        await eval_js(
            page,
            """() => { const live = document.getElementById('weather-live');
                       if (!live.checked) live.click();
                       document.getElementById('widget-card-weather').click(); }""",
        )
        await wait_js(page, "() => document.querySelector('#widget-card-weather.widget-active')")
        await wait_calls(page, "get_weather_preview", 1)
        assert await eval_js(page, quarter_hour, _QUARTER_HOUR_MS) == 1
        pushed = await calls(page, "toggle_weather_sync")
        assert pushed[-1] == ["toggle_weather_sync", PANEL, True], "the panel's own frames are the daemon's job"

        await _tab(page, "routines")
        assert await eval_js(page, "() => document.querySelectorAll('.widget-active').length") == 0
        assert await eval_js(page, quarter_hour, _QUARTER_HOUR_MS) == 0, "nobody is looking at the weather"


@pytest.mark.asyncio
async def test_the_mirror_card_starts_stops_and_saves_its_rules():
    async with open_page(_MIRROR) as page:
        await _tab(page, "data-sources")
        await eval_js(page, "() => document.getElementById('macnotif-toggle').click()")
        await wait_js(page, "() => document.getElementById('macnotif-status-pill').textContent === 'running'")
        assert len(await calls(page, "start_notification_listener")) == 1
        detail = await eval_js(page, "() => document.getElementById('macnotif-detail').textContent")
        assert "seen:      4" in detail and "dropped:   1" in detail, detail

        await eval_js(page, "() => document.getElementById('macnotif-toggle').click()")
        await wait_js(page, "() => document.getElementById('macnotif-status-pill').textContent === 'stopped'")
        assert len(await calls(page, "stop_notification_listener")) == 1

        said = "() => document.getElementById('macnotif-rules-msg').textContent"
        type_rules = """(t) => { const el = document.getElementById('macnotif-rules-json');
                                 el.value = t; el.dispatchEvent(new Event('input', {bubbles: true})); }"""
        assert json.loads(await eval_js(page, "() => document.getElementById('macnotif-rules-json').value")) == [
            {"match": "mail", "type": 7}
        ]
        await eval_js(page, type_rules, '[{"match": "broken"}]')
        assert "unsaved" in await eval_js(page, said)
        await eval_js(page, "() => document.getElementById('macnotif-rules-save').click()")
        await wait_js(page, f"() => ({said})().includes('not a rule list')")

        await eval_js(page, type_rules, '[{"match": "chat", "type": 1}]')
        await eval_js(page, "() => document.getElementById('macnotif-rules-save').click()")
        await wait_js(page, f"() => ({said})() === 'saved'")
        await eval_js(page, "() => document.getElementById('macnotif-rules-reset').click()")
        await wait_js(page, f"() => ({said})().includes('defaults')")
        sent = [text for _name, text in await calls(page, "save_notification_routing")]
        assert sent == ['[{"match": "broken"}]', '[{"match": "chat", "type": 1}]', "[]"]


@pytest.mark.asyncio
async def test_the_mirror_switch_goes_back_when_the_listener_does_not_start():
    refused = """{ start_notification_listener: () => ({ok: false, error: 'no database'}),
      get_notification_listener_status: () => ({platform_supported: true, running: false, error: 'no database'}) }"""
    async with open_page(refused) as page:
        await _tab(page, "data-sources")
        await eval_js(page, "() => document.getElementById('macnotif-toggle').click()")
        await wait_toast(page, "Mirroring did not start: no database. Then turn it on again.", kind="error")
        await wait_js(page, "() => !document.getElementById('macnotif-toggle').checked")
        await wait_js(page, "() => document.getElementById('macnotif-detail').textContent.includes('no database')")


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", ["theme-light", "theme-dark"])
async def test_a_refused_mirror_names_the_program_that_needs_the_permission(theme):
    app = "/Applications/Divoom.app/Contents/Helpers/divoomd.app"
    refused = f"""() => ({{platform_supported: true, running: false, error: 'refused',
      error_code: 'notification_db_unreadable', full_disk_access_for: '{app}'}})"""
    api = f"{{ start_notification_listener: {refused}, get_notification_listener_status: {refused} }}"
    async with open_page(api) as page:
        await _tab(page, "data-sources")
        await eval_js(
            page,
            "(t) => { document.body.classList.remove('theme-light', 'theme-dark'); document.body.classList.add(t); }",
            theme,
        )
        await eval_js(page, "() => document.getElementById('macnotif-toggle').click()")
        await wait_js(page, "() => document.querySelector('.mac-permissions-popup')")
        steps, path, colours = await eval_js(
            page,
            """() => { const box = document.querySelector('.mac-permissions-popup');
                const text = getComputedStyle(box).color;
                return [box.innerText, box.querySelector('input')?.value,
                        [...box.querySelectorAll('p, li, b')].map(e => getComputedStyle(e).color === text)]; }""",
        )
        assert "divoomd" in steps and "Full Disk Access" in steps
        assert "python" not in steps.lower()
        assert path == app
        assert colours and all(colours), "every step is in the theme's text colour: white on white is no step"
        detail = "() => document.getElementById('macnotif-detail').textContent"
        await wait_js(page, f"() => ({detail})().includes('divoomd needs Full Disk Access')")
        await page.click("#mac-permissions-close")
        await wait_js(page, "() => !document.querySelector('.mac-permissions-popup')")


@pytest.mark.asyncio
async def test_the_auto_sync_schedule_is_saved_as_it_is_picked():
    stored = "{ get_hot_channel_config: () => JSON.stringify({enabled: false, interval: 21600}) }"
    async with open_page(stored) as page:
        await _tab(page, "routines")
        lit = "() => document.querySelector('#routines-interval-tabs .tab-btn.active')?.textContent.trim()"
        await wait_js(page, f"() => ({lit})() === '6h'")

        picks = await eval_js(
            page,
            """() => [...document.querySelectorAll('#routines-interval-tabs .tab-btn')]
                   .map(b => { b.click(); return b.textContent.trim(); })""",
        )
        assert picks == ["1h", "6h", "12h", "24h", "7d", "30d"]
        saved = [json.loads(text) for _name, text in await wait_calls(page, "save_hot_channel_config", 6)]
        hours = [cfg["interval"] / 3600 for cfg in saved]
        assert hours == [1, 6, 12, 24, 7 * 24, 30 * 24], "each label is the interval it saves"

        await eval_js(page, "() => document.getElementById('routines-auto-sync-enabled').click()")
        saved = await wait_calls(page, "save_hot_channel_config", 7)
        assert json.loads(saved[-1][1]) == {"enabled": True, "interval": 30 * 24 * 3600}
        await wait_js(page, "() => document.getElementById('routines-auto-sync-status').textContent === 'Auto-sync on'")


@pytest.mark.asyncio
async def test_the_channel_tabs_send_what_they_stand_for():
    async with open_page() as page:
        for channel in ("ambient", "text", "sessions"):
            await page.click(f".tab-btn[data-channel='{channel}']")
            await wait_js(page, f"() => document.getElementById('panel-{channel}').getClientRects().length > 0")
        await page.click(".tab-btn[data-channel='scoreboard']")
        await wait_calls(page, "switch_channel", 1)
        assert await calls(page, "switch_channel") == [["switch_channel", PANEL, "scoreboard"]], (
            "ambient, text and sessions have their own push: opening one sends nothing"
        )

        enter = """([team, n]) => { const el = document.getElementById(`scoreboard-${team}`);
            el.value = n; el.dispatchEvent(new Event('change', {bubbles: true})); }"""
        await eval_js(page, enter, ["red", 12])
        await wait_toast(page, "Score: 12\u20130")
        await eval_js(page, enter, ["blue", 34])
        await wait_toast(page, "Score: 12\u201334")
        await page.click("#scoreboard-reset-btn")
        sent = await wait_calls(page, "set_scoreboard", 3)
        assert sent == [
            ["set_scoreboard", PANEL, 1, 12, 0],
            ["set_scoreboard", PANEL, 1, 12, 34],
            ["set_scoreboard", PANEL, 1, 0, 0],
        ]
        assert await eval_js(
            page, "() => ['red', 'blue'].map(c => document.getElementById(`scoreboard-${c}`).value)"
        ) == ["0", "0"]


@pytest.mark.asyncio
async def test_the_ambient_colour_shows_only_for_the_mode_that_uses_it():
    """The page's own start-up timers run after the pick: none may bring the
    colour controls back."""
    shown = """() => ['ambient-color-controls', 'ambient-favorites-grid'].map(
        id => getComputedStyle(document.getElementById(id)).display).join()"""
    async with open_page(held_ms=300) as page:
        await page.click(".tab-btn[data-channel='ambient']")
        pick = "(m) => document.querySelector(`#ambient-mode-grid [data-value='${m}']`).click()"
        for mode, display in ((2, "none,none"), (0, "flex,flex")):
            await eval_js(page, pick, mode)
            await wait_js(page, f"() => ({shown})() === '{display}'")
            await page_clock.advance(page, 1000)
            assert await eval_js(page, shown) == display


@pytest.mark.asyncio
async def test_the_brightness_thumb_is_as_bright_as_the_panel_and_volume_stops_at_15():
    async with open_page() as page:
        slide = """(v) => { const el = document.getElementById('global-brightness-slider');
            el.value = v; el.dispatchEvent(new Event('input', {bubbles: true}));
            return el.style.getPropertyValue('--thumb-color').replace(/ /g, ''); }"""
        assert [await eval_js(page, slide, v) for v in (0, 40, 100)] == [
            "rgb(0,0,0)",
            "rgb(102,102,102)",
            "rgb(255,255,255)",
        ]
        ends = """() => { const el = document.getElementById('appbar-volume-slider');
            return [-1, 99].map(v => { el.value = v; return el.value; }); }"""
        assert await eval_js(page, ends) == ["0", "15"], "the panel's own volume steps"


@pytest.mark.asyncio
async def test_a_sync_row_names_the_panel_and_saves_its_switch():
    """The row shows the name, never the address: the address is only its key."""
    rows = """{ get_sync_candidates: () => JSON.stringify([
        {address: 'AA:01', name: 'Desk', selected: true}, {address: 'AA:02', name: 'Shelf', selected: false}]) }"""
    async with open_page(rows) as page:
        await _tab(page, "routines")
        await wait_js(page, "() => document.querySelectorAll('#sync-targets-list .sync-device-row').length === 2")
        shown = await eval_js(
            page,
            """() => [...document.querySelectorAll('#sync-targets-list .sync-device-row')]
                   .map(r => [r.querySelector('.target-name').textContent, r.querySelector('input').checked,
                              r.textContent.includes('AA:')])""",
        )
        assert shown == [["Desk", True, False], ["Shelf", False, False]]
        await eval_js(page, "() => document.querySelector(\"#sync-targets-list input[value='AA:02']\").click()")
        sent = await wait_calls(page, "set_sync_targets", 1)
        assert json.loads(sent[0][1]) == {"checked": ["AA:01", "AA:02"], "known": ["AA:01", "AA:02"]}


@pytest.mark.asyncio
async def test_a_factory_reset_needs_both_answers():
    async with open_page() as page:
        await _tab(page, "device-settings")
        answer = """([yes, word]) => { window.confirm = () => yes; window.prompt = () => word;
            document.getElementById('factory-reset-btn').click();
            return window.__calls.filter(c => c[0] === 'factory_reset'); }"""
        for refused in ([False, "RESET"], [True, None], [True, "reset"]):
            assert await eval_js(page, answer, refused) == [], refused
        assert await eval_js(page, answer, [True, "RESET"]) == [["factory_reset", PANEL, "RESET"]]


@pytest.mark.asyncio
async def test_a_connect_with_no_backend_does_not_stay_on_connecting():
    async with open_page() as page:
        await eval_js(page, f"() => {{ delete window.pywebview; window.connectDevice('Desk', '{PANEL}'); }}")
        await wait_toast(page, "Backend not ready", kind="error")
        dot = await eval_js(page, "() => document.getElementById('global-status-dot').getAttribute('aria-label')")
        assert dot.startswith("Connection status: disconnected"), dot


# A bridge whose channel writes answer when the test says so: `__held` keeps each
# write's reply, in the order they were sent.
_HELD = """(() => { window.__held = [];
  const held = () => new Promise((ok, no) => window.__held.push({ok, no}));
  return {set_scoreboard: held, set_clock: held, set_solid_light: held, switch_channel: held}; })()"""
_ANSWER = """async ([n, how]) => { const h = window.__held[n];
    if (how === 'throws') h.no(new Error('bridge gone'));
    else h.ok(how === 'taken' ? {success: true} : {success: false, error: 'refused'});
    await new Promise(r => setTimeout(r)); }"""
_ENTER = """([id, v, ev]) => { const el = document.getElementById(id);
    el.value = v; el.dispatchEvent(new Event(ev, {bubbles: true})); }"""
_KEPT = "(ch) => window.ChannelSettings.of(window.DisplayPreviewRegistry.getActive(), ch)"
_SCORES = "() => ['red', 'blue'].map(c => document.getElementById(`scoreboard-${c}`).value).join()"


@pytest.mark.asyncio
async def test_two_scores_typed_before_the_panel_answers_are_both_kept():
    async with open_page(_HELD) as page:

        async def score(red, blue):
            """Type both with no answer in between; returns the two writes."""
            await forget_calls(page)
            await eval_js(page, "() => { window.__held.length = 0; }")
            await eval_js(page, _ENTER, ["scoreboard-red", red, "change"])
            await eval_js(page, _ENTER, ["scoreboard-blue", blue, "change"])
            return [c[3:] for c in await wait_calls(page, "set_scoreboard", 2)]

        async def answer(n, how):
            await eval_js(page, _ANSWER, [n, how])

        assert await score(12, 34) == [[12, 0], [12, 34]], "the last write carries both"
        await answer(0, "taken")
        assert await eval_js(page, _SCORES) == "12,34", "the first answer does not undo the second score"
        await answer(1, "taken")
        assert await eval_js(page, _KEPT, "scoreboard") == {"red": 12, "blue": 34}

        # The answers cross: the older one is not the panel's state any more.
        await score(1, 2)
        await answer(1, "taken")
        await answer(0, "taken")
        assert await eval_js(page, _KEPT, "scoreboard") == {"red": 1, "blue": 2}

        # The first is refused, the second carried its score and is taken.
        await score(5, 6)
        await answer(0, "refused")
        assert await eval_js(page, _SCORES) == "5,6", "a later write still carries the refused score"
        await answer(1, "taken")
        assert await eval_js(page, _KEPT, "scoreboard") == {"red": 5, "blue": 6}

        # Both fail, one by an answer and one by the bridge: back to what the panel has.
        await score(7, 8)
        await answer(1, "refused")
        await answer(0, "throws")
        await wait_toast(page, "Failed to set scoreboard: bridge gone", kind="error")
        assert await eval_js(page, _SCORES) == "5,6", "a refused write puts the controls back"
        assert await eval_js(page, _KEPT, "scoreboard") == {"red": 5, "blue": 6}
        assert (await score(9, 6))[0] == [9, 6], "a failed write is not carried by the next one"


@pytest.mark.asyncio
async def test_a_quick_second_pick_keeps_the_first_on_every_channel():
    pick = "([grid, v]) => document.querySelector(`#${grid} [data-value='${v}']`).click()"
    async with open_page(_HELD) as page:
        await eval_js(page, pick, ["clock-faces-grid", 2])
        await eval_js(page, _ENTER, ["clock-color-input", "#ff0000", "input"])
        clock = (await wait_calls(page, "set_clock", 2))[-1]
        assert clock[2:] == [2, "#ff0000"], f"the colour is sent with the face just picked: {clock}"

        await eval_js(page, "() => { window.__held.length = 0; }")
        await eval_js(page, _ENTER, ["ambient-color-input", "#00ff00", "change"])
        await eval_js(page, pick, ["ambient-mode-grid", 2])
        light = (await wait_calls(page, "set_solid_light", 2))[-1]
        assert (light[2], light[4]) == ("#00ff00", 2), f"the mode is sent with the colour just picked: {light}"


@pytest.mark.asyncio
async def test_an_ambient_tile_is_lit_when_the_panel_takes_the_mode_not_at_the_click():
    """A panel over the LAN cannot show modes 1 to 4 and refuses them."""
    lit = "() => [...document.querySelectorAll('.ambient-mode-active')].map(el => el.dataset.value).join()"
    async with open_page(_HELD) as page:
        for n, how, after in ((0, "refused", "0"), (1, "taken", "2")):
            await eval_js(page, "() => document.querySelector(`#ambient-mode-grid [data-value='2']`).click()")
            await wait_calls(page, "set_solid_light", n + 1)
            assert await eval_js(page, lit) == "0", "the click itself lights nothing"
            await eval_js(page, _ANSWER, [n, how])
            assert await eval_js(page, lit) == after, how


@pytest.mark.asyncio
async def test_a_late_answer_to_a_tab_press_does_not_put_an_old_score_back():
    async with open_page(_HELD) as page:
        await page.click(".tab-btn[data-channel='scoreboard']")
        await wait_calls(page, "switch_channel", 1)
        await eval_js(page, _ENTER, ["scoreboard-red", 12, "change"])
        await wait_calls(page, "set_scoreboard", 1)
        await eval_js(page, _ANSWER, [1, "taken"])
        await eval_js(page, _ANSWER, [0, "taken"])
        assert await eval_js(page, _KEPT, "scoreboard") == {"red": 12, "blue": 0}
