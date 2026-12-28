"""What the page says is on, what failed, and who a button changes (DV.PAGEFAULTS).

* No mark is green before the daemon or a panel answered: the dot beside BENCH was green in the
  page itself, and shone while the bench said the daemon did not answer.
* The power button brings a panel back at the level it had, not at 85.
* "Split & Push" with no wall room goes to every panel: the button says how many.
* A failure names the panel, the reason and the next step, stays until it is dismissed or
  replaced, and is announced; a connect that is running and a reset that was cancelled are
  neither a failure nor a success.

Playwright runs the real page (naming it here puts this file on the shared browser's event loop).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.support import page_clock
from tests.support.browser import add_init_js, eval_js, launch, require_browser, wait_js, wait_toast
from tests.support.web_ui_page import INDEX_HTML, PANEL, calls, open_page, wait_calls

REPO = Path(__file__).resolve().parents[1]
A, B, C = PANEL, "AA:SHELF", "BB:HALL"
_TOAST_LEAVES_MS = 60_000


# -- 1. what is on -----------------------------------------------------------


@pytest.mark.asyncio
async def test_no_mark_is_green_while_the_daemon_is_silent():
    require_browser()
    from playwright.async_api import async_playwright

    marks = "() => [...document.querySelectorAll('.spatial-jewel')].map(e => [e.id, e.className])"
    async with async_playwright() as p:
        browser = await launch(p)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            await add_init_js(
                page, "window.pywebview = { api: new Proxy({}, { get: () => () => new Promise(() => {}) }) };"
            )
            await page.goto(f"file://{INDEX_HTML}")
            await wait_js(page, "() => !!window.SpatialStage && !!window.PanelLevels")
            shown = await eval_js(page, marks)
            assert [m for m in shown if "online" in m[1]] == [], "nothing answered, so nothing is on"
        finally:
            await browser.close()


def test_the_page_itself_calls_nothing_online():
    """Before any script has run: a mark's first state is the page's own word."""
    written = re.findall(r'class="spatial-jewel[^"]*"', INDEX_HTML.read_text(encoding="utf-8"))
    assert written == ['class="spatial-jewel standby"'], written


# -- 2. the level a panel comes back at --------------------------------------

_LEVELS = (
    (
        """(() => { window.__levels = {'%A%': 40, '%B%': 90}; window.__refuse = false;
  return { get_panel_levels: mac => JSON.stringify(window.__levels[mac] === undefined ? {ok: false}
             : {ok: true, mac, brightness: window.__levels[mac], volume: 7}),
           set_brightness: (mac, v) => { if (window.__refuse) return {success: false, error: 'no answer'};
             if (mac in window.__levels) window.__levels[mac] = v; return {success: true}; } }; })()"""
    )
    .replace("%A%", A)
    .replace("%B%", B)
)
_POWER = "() => document.getElementById('deck-device-power').click()"
_SHOWS = "() => document.getElementById('global-brightness-value').textContent === '%s'"


async def _fleet(page, *macs: str) -> None:
    names = {A: "Desk", B: "Shelf", C: "Hall"}
    await eval_js(
        page,
        """(devices) => window.Divoom.onOwnedDevices({type: 'owned_devices', devices})""",
        [{"address": m, "name": names[m], "kind": "clock", "state": "active"} for m in macs],
    )


async def _select(page, mac: str) -> None:
    await eval_js(page, "(mac) => window.Divoom.onSelection({type: 'selection', mac})", mac)


async def _power(page, count: int) -> list:
    await eval_js(page, _POWER)
    return (await wait_calls(page, "set_brightness", count))[-1]


@pytest.mark.asyncio
async def test_a_panel_comes_back_at_the_level_it_had():
    async with open_page(_LEVELS) as page:
        await wait_js(page, _SHOWS % "40%")
        assert await _power(page, 1) == ["set_brightness", A, 0]
        assert await _power(page, 2) == ["set_brightness", A, 40]

        # Each panel its own, and one panel's level is never the other's.
        await _fleet(page, A, B)
        await _select(page, B)
        await wait_js(page, _SHOWS % "90%")
        assert await _power(page, 3) == ["set_brightness", B, 0]
        await _select(page, A)
        await wait_js(page, _SHOWS % "40%")
        assert await _power(page, 4) == ["set_brightness", A, 0]
        await _select(page, B)
        await wait_js(page, _SHOWS % "0%")
        assert await _power(page, 5) == ["set_brightness", B, 90]


@pytest.mark.asyncio
async def test_the_level_is_kept_for_a_page_opened_while_the_panel_is_off():
    async with open_page(_LEVELS) as page:
        await wait_js(page, _SHOWS % "40%")
        await _power(page, 1)
        await wait_toast(page, "Brightness set to 0%")
        await page.reload()  # the fake panel starts at 40 again: this page must find it off
        await wait_js(page, "() => !!window.SpatialStage && !!window.PanelLevels")
        await eval_js(page, "([mac]) => { window.__levels[mac] = 0; }", [A])
        await _fleet(page, A)
        await _select(page, A)
        await wait_js(page, _SHOWS % "0%")
        assert (await _power(page, 1)) == ["set_brightness", A, 40]


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["0", "undefined"])
async def test_no_level_is_made_up_for_a_panel_that_never_said_one(level):
    api = _LEVELS.replace(f"'{A}': 40", f"'{A}': {level}")
    async with open_page(api) as page:
        await wait_js(page, _SHOWS % ("0%" if level == "0" else "\u2013"))
        await eval_js(page, _POWER)
        said = await wait_toast(page, "Desk has not said how bright it was", kind="info")
        assert "slider" in said["message"]
        assert await calls(page, "set_brightness") == []


@pytest.mark.asyncio
async def test_a_level_the_panel_refused_is_not_shown_as_its_own():
    async with open_page(_LEVELS) as page:
        await wait_js(page, _SHOWS % "40%")
        await eval_js(page, "() => { window.__refuse = true; }")
        await _power(page, 1)
        await wait_toast(page, "Desk: Brightness was not set: no answer", kind="error")
        await wait_js(page, _SHOWS % "40%")


@pytest.mark.asyncio
async def test_two_quick_presses_are_off_and_on():
    """The second press answers the first one, whose write is still on its way."""
    async with open_page(_LEVELS) as page:
        await wait_js(page, _SHOWS % "40%")
        await eval_js(
            page, "() => { for (let i = 0; i < 2; i++) document.getElementById('deck-device-power').click(); }"
        )
        sent = await wait_calls(page, "set_brightness", 2)
        assert [c[2] for c in sent] == [0, 40]


_PLACED = (
    (
        """{ get_topology: () => ({success: true, screens: [], topology: {rooms: ['Desk'], devices: {
    '%A%': {x: 0, y: 0}, '%B%': {x: 300, y: 0}, '%C%': {x: 600, y: 0} }}}), """
    )
    .replace("%A%", A)
    .replace("%B%", B)
    .replace("%C%", C)
)
_BENCH = _LEVELS.replace("return { ", "return " + _PLACED)


async def _choose_the_wall(page) -> None:
    await eval_js(
        page,
        """([a, b]) => { window.DivoomState.assignedSlots = {[a]: {name: 'Desk'}, [b]: {name: 'Shelf'}};
            document.getElementById('banner-device-mac').textContent = 'MatrixWall';
            window.PanelLevels.show('MatrixWall'); }""",
        [A, B],
    )


@pytest.mark.asyncio
async def test_the_wall_comes_back_with_each_panel_at_its_own_level():
    async with open_page(_BENCH) as page:
        await _fleet(page, A, B)
        await wait_js(page, "() => window.SpatialRooms.isLoaded()")
        for mac, level in ((B, "90%"), (A, "40%")):
            await _select(page, mac)
            await wait_js(page, _SHOWS % level)
        await _choose_the_wall(page)
        assert await _power(page, 1) == ["set_brightness", "MatrixWall", 0], "one write turns the wall off"
        await wait_toast(page, "Wall brightness set to 0%")
        await eval_js(page, _POWER)
        sent = await wait_calls(page, "set_brightness", 3)
        assert sorted(sent[1:]) == sorted([["set_brightness", A, 40], ["set_brightness", B, 90]])
        await wait_toast(page, "Each panel is back at its own level", kind="success")


@pytest.mark.asyncio
async def test_a_wall_panel_with_no_known_level_is_named_and_sent_none():
    async with open_page(_BENCH.replace(f"'{B}': 90", f"'{B}': 0")) as page:
        await _fleet(page, A, B)
        for mac, level in ((B, "0%"), (A, "40%")):
            await _select(page, mac)
            await wait_js(page, _SHOWS % level)
        await _choose_the_wall(page)
        await _power(page, 1)
        await wait_toast(page, "Wall brightness set to 0%")
        await eval_js(page, _POWER)
        await wait_toast(page, "Shelf did not take its level (it has not said how bright it was", kind="error")
        assert (await calls(page, "set_brightness"))[1:] == [["set_brightness", A, 40]]


# -- 3. whom the wall button changes -----------------------------------------


@pytest.mark.asyncio
async def test_the_wall_button_says_whom_it_changes():
    label = "() => document.getElementById('apply-wall-art').textContent"
    async with open_page(_BENCH) as page:
        await _fleet(page, A, B, C)
        await wait_js(page, "() => document.getElementById('apply-wall-art').textContent === 'Send to all 3 panels'")

        # A room called Wall narrows it, from the bench's own room menu.
        await eval_js(page, "([mac]) => window.SpatialRooms.assignRoom(mac, 'Wall')", [B])
        await wait_js(page, "() => document.getElementById('apply-wall-art').textContent !== 'Send to all 3 panels'")
        assert await eval_js(page, label) == "Send to 1 panel in Wall"

        # And it is the truth: the click sends to the panels it named.
        await eval_js(
            page,
            "() => { document.getElementById('file-path-input').value = '/art.png';"
            " window.__calls.length = 0; document.getElementById('apply-wall-art').click(); }",
        )
        sent = await wait_calls(page, "update_wall_slots", 1)
        assert list(json.loads(sent[0][1])) == [B]
        await wait_toast(page, "Splitting the image", kind="info")


# -- 4. what failed ----------------------------------------------------------

_TOAST = """() => { const t = document.getElementById('toast');
    return { shown: t.classList.contains('show'), seen: getComputedStyle(t).visibility === 'visible',
             role: t.getAttribute('role'), kind: t.className.replace('toast', '').replace('show', '').trim(),
             text: t.textContent, dismiss: !!t.querySelector('.toast-dismiss') }; }"""
_REFUSED = """{ set_timer: () => ({success: false, error: 'the panel did not answer', code: 'device_failed'}),
  set_noise: () => ({success: true}) }"""
_STOPWATCH = "() => document.querySelector('.tool-timer-btn[data-action=\"start\"]').click()"


@pytest.mark.asyncio
async def test_a_failure_names_panel_reason_and_next_step_and_stays():
    async with open_page(_REFUSED, held_ms=1000) as page:
        await eval_js(page, _STOPWATCH)
        await wait_toast(page, "the panel did not answer", kind="error")
        said = await eval_js(page, _TOAST)
        assert said["text"].startswith("Desk: "), said
        assert said["text"].endswith("Check that the panel is on and near, then try again."), said
        assert (said["role"], said["dismiss"]) == ("alert", True)

        await page_clock.advance(page, _TOAST_LEAVES_MS)
        assert (await eval_js(page, _TOAST))["shown"], "a failure leaves when it is dismissed, not by a clock"
        await eval_js(page, "() => document.querySelector('#toast .toast-dismiss').click()")
        assert not (await eval_js(page, _TOAST))["shown"]


@pytest.mark.asyncio
async def test_a_success_is_a_status_and_goes():
    async with open_page(_REFUSED, held_ms=1000) as page:
        await eval_js(page, "() => document.getElementById('noise-start-btn').click()")
        await wait_toast(page, "Noise meter", kind="success")
        said = await eval_js(page, _TOAST)
        assert (said["role"], said["dismiss"], said["shown"]) == ("status", False, True), said
        await page_clock.advance(page, _TOAST_LEAVES_MS)
        assert not (await eval_js(page, _TOAST))["shown"]


@pytest.mark.asyncio
async def test_the_timer_of_an_older_message_does_not_close_a_newer_one():
    async with open_page(held_ms=1000) as page:
        await eval_js(page, "() => window.showToast('first', 'success')")
        await page_clock.advance(page, 2500)
        await eval_js(page, "() => window.showToast('second', 'success')")
        await page_clock.advance(page, 1000)  # the first one's three seconds are over
        assert (await eval_js(page, _TOAST))["shown"]
        await eval_js(page, "() => { window.showToast('third', 'error'); window.showToast('fourth', 'error'); }")
        await page_clock.advance(page, _TOAST_LEAVES_MS)
        said = await eval_js(page, _TOAST)
        assert (said["shown"], said["text"]) == (True, "fourth")


@pytest.mark.asyncio
async def test_a_hidden_message_cannot_be_reached():
    """Its Dismiss button would else stay in the tab order, below the window's edge."""
    async with open_page(held_ms=1000) as page:
        assert not (await eval_js(page, _TOAST))["seen"]
        await eval_js(page, "() => window.showToast('x', 'error')")
        await wait_js(page, "() => getComputedStyle(document.getElementById('toast')).visibility === 'visible'")
        await eval_js(page, "() => document.querySelector('#toast .toast-dismiss').click()")
        await wait_js(page, "() => getComputedStyle(document.getElementById('toast')).visibility === 'hidden'")


@pytest.mark.asyncio
async def test_a_cancelled_reset_and_a_running_connect_are_neither_error_nor_success():
    async with open_page("{ connect_single_device: () => new Promise(() => {}) }") as page:
        await eval_js(
            page,
            "() => { window.confirm = () => true; window.prompt = () => null;"
            " document.getElementById('factory-reset-btn').click(); }",
        )
        await wait_toast(page, "Factory reset cancelled", kind="info")
        assert await calls(page, "factory_reset") == []
        await eval_js(page, f"() => window.connectDevice('Desk', '{PANEL}')")
        await wait_toast(page, "Connecting to Desk", kind="info")
        assert (await eval_js(page, _TOAST))["role"] == "status"


#: Every one-panel action of the page that a panel can refuse: the bridge method, and its gesture.
_ACTIONS = {
    "start_sleep": "document.getElementById('sleep-start-btn').click()",
    "stop_sleep": "document.getElementById('sleep-stop-btn').click()",
    "set_timer": "document.querySelector('.tool-timer-btn').click()",
    "set_countdown": "document.getElementById('countdown-start-btn').click()",
    "set_noise": "document.getElementById('noise-start-btn').click()",
    "sync_time": "document.getElementById('sync-time-btn').click()",
    "set_device_name": """(() => { document.getElementById('device-name-input').value = 'New';
                                   document.getElementById('device-name-save').click(); })()""",
    "set_memorial": "document.getElementById('memorial-save').click()",
    "send_notification": "document.getElementById('notif-send').click()",
    "set_fm_frequency": "document.getElementById('fm-tune-btn').click()",
    "factory_reset": """(() => { window.confirm = () => true; window.prompt = () => 'RESET';
                                 document.getElementById('factory-reset-btn').click(); })()""",
    "set_auto_power_off": """(() => { document.getElementById('auto-off-min').value = '5';
                                      document.getElementById('auto-off-save').click(); })()""",
}


@pytest.mark.asyncio
async def test_every_refused_action_says_which_panel_why_and_what_to_do():
    refuse = "() => ({success: false, error: 'the link is gone', code: 'device_disconnected'})"
    api = "{" + ", ".join(f"{name}: {refuse}" for name in _ACTIONS) + "}"
    async with open_page(api) as page:
        for name, gesture in _ACTIONS.items():
            await eval_js(page, "() => { window.__divoomToasts.length = 0; }")
            await eval_js(page, f"() => {{ {gesture}; }}")
            said = await wait_toast(page, "the link is gone", kind="error")
            assert re.match(r"Desk: .+: the link is gone\. Connect it ", said["message"]), (name, said["message"])


@pytest.mark.asyncio
async def test_a_wi_fi_action_refused_names_the_panel_and_its_link():
    """Its reply is a LAN call's (`{ok, error, cause}`) and already says what was asked."""
    api = """{ send_danmaku_text: () => ({ok: false, cause: 'no_lan_capability',
      error: 'Could not send the overlay: this device is connected over Bluetooth, which has no LAN API'}) }"""
    async with open_page(api) as page:
        await eval_js(
            page,
            "() => { document.getElementById('text-content-input').value = 'HI';"
            " document.getElementById('send-danmaku-btn').click(); }",
        )
        said = await wait_toast(page, "Bluetooth", kind="error", transport="LAN")
        assert said["message"].startswith("Desk: Could not send the overlay: this device"), said


@pytest.mark.asyncio
async def test_all_alarms_are_called_cleared_only_when_every_one_is():
    alarms = json.dumps([{"status": 1, "hour": hour, "minute": 0, "week": 0} for hour in (7, 8)])
    api = f"""{{ get_alarms: () => '{alarms}',
      set_alarm: (mac, i) => i === 1 && !window.__takes
        ? {{success: false, error: 'no answer'}} : {{success: true}} }}"""
    clear = "() => document.getElementById('alarms-clear-btn').click()"
    listed = "() => document.querySelectorAll('#alarms-list .alarm-row').length === 2"
    async with open_page(api) as page:
        for takes, said in (
            (False, "Desk: Failed to clear alarm: no answer. Try again."),
            (True, "All alarms cleared"),
        ):
            await page.click(".nav-btn[data-tab='routines']")
            await page.click("[data-routines-tab='routines-time']")
            await wait_js(page, listed)
            await eval_js(page, "(takes) => { window.__takes = takes; window.__divoomToasts.length = 0; }", takes)
            await eval_js(page, clear)
            await wait_toast(page, said)
            heard = [t["message"] for t in await eval_js(page, "() => window.__divoomToasts")]
            assert heard == [said], "an alarm that stayed is not called cleared"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["keep-daemon-toggle", "quit-menubar-toggle"])
async def test_a_setting_that_was_not_written_goes_back(name):
    api = "{ set_keep_daemon_alive: () => false, set_quit_menubar_on_exit: () => false }"
    async with open_page(api) as page:
        had = await eval_js(page, "(id) => document.getElementById(id).checked", name)
        await eval_js(page, "(id) => document.getElementById(id).click()", name)
        await wait_toast(page, "the settings file could not be written", kind="error")
        assert await eval_js(page, "(id) => document.getElementById(id).checked", name) == had


@pytest.mark.asyncio
async def test_a_wi_fi_panel_that_was_not_deleted_is_said():
    api = """{ load_lan_devices: () => JSON.stringify([{ip: '192.0.2.7', token_saved: true}]),
      delete_lan_device: () => false }"""
    async with open_page(api) as page:
        await eval_js(page, "() => window.loadLanDevices()")
        await wait_js(page, "() => document.querySelector('#lan-device-list td:last-child button')")
        await eval_js(page, "() => document.querySelector('#lan-device-list td:last-child button').click()")
        await wait_toast(page, "192.0.2.7 was not deleted: the settings file could not be written.", kind="error")


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["the panel is held by another program", ""])
async def test_a_connect_that_failed_says_what_the_daemon_said(reason):
    """And no more than it said: "asleep" or "away" is the daemon's to say."""
    api = f"{{ connect_single_device: () => false, get_last_connect_error: () => {json.dumps(reason)} }}"
    async with open_page(api) as page:
        await eval_js(page, f"() => window.connectDevice('Desk', '{PANEL}')")
        said = await wait_toast(page, "Desk", kind="error")
        assert said["message"] == f"Desk: It did not connect: {reason or 'no reason was given'}. Try again."


def test_every_refusal_of_the_daemon_has_a_next_step():
    """The page's table names every code the daemon can send a panel write."""
    source = (REPO / "divoomd" / "src" / "error_code.rs").read_text(encoding="utf-8")
    codes = set(re.findall(r'Self::\w+ => "(\w+)"', source))
    assert "device_failed" in codes, "the codes were not found"
    page = (REPO / "divoom_gui" / "web_ui" / "display_write.js").read_text(encoding="utf-8")
    table = page[page.index("const NEXT = {") : page.index("};", page.index("const NEXT = {"))]
    # The notification database's three belong to the mirror card, not to a panel.
    named = set(re.findall(r"^\s+(\w+):", table, re.M))
    assert named == {c for c in codes if not c.startswith("notification_db")}
