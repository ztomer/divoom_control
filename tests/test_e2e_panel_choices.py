"""A panel choice that was not kept is said, and shown as it is (DV.PANELCHOICES).

The Routines card ignored a refused save, so its switch showed a panel the push never went to;
Settings took any text for a Wi-Fi panel's address. Playwright runs the real page (naming playwright here
puts this file on the shared browser's event loop).
"""

from __future__ import annotations

import json

import pytest

from tests.support.browser import eval_js, wait_js, wait_toast
from tests.support.web_ui_page import PANEL, calls, forget_calls, open_page, wait_calls

_SYNC = """{ __saved: [true, false], __answers: %s,
  get_sync_candidates: () => JSON.stringify([
    {address: 'AA:01', name: 'Desk', selected: window.__api.__saved[0]},
    {address: 'AA:02', name: 'Shelf', selected: window.__api.__saved[1]}]),
  set_sync_targets: text => {
    const answer = window.__api.__answers.shift();
    if (answer === true) window.__api.__saved = ['AA:01', 'AA:02'].map(a => JSON.parse(text).checked.includes(a));
    if (answer === 'raise') throw new Error('bridge');
    return answer;
  } }"""
_SWITCHES = "() => [...document.querySelectorAll('#sync-targets-list input')].map(i => i.checked)"
_FLIP = "(mac) => document.querySelector(`#sync-targets-list input[value='${mac}']`).click()"


async def _sync_card(page):
    await page.click('.nav-btn[data-tab="routines"]')
    await wait_js(page, "() => document.querySelectorAll('#sync-targets-list input').length === 2")


@pytest.mark.asyncio
async def test_a_sync_switch_that_was_not_saved_goes_back_and_says_so():
    async with open_page(_SYNC % "[false, true]") as page:
        await _sync_card(page)
        await eval_js(page, _FLIP, "AA:02")
        await wait_toast(page, "Shelf was not changed: the list of panels could not be saved.", kind="error")
        await wait_js(page, f"() => ({_SWITCHES})().join() === 'true,false'")
        # The state the next save sends went back too, not only the picture.
        await eval_js(page, _FLIP, "AA:01")
        sent = await wait_calls(page, "set_sync_targets", 2)
        assert json.loads(sent[1][1]) == {"checked": [], "known": ["AA:01", "AA:02"]}


#: A bridge that works each call on a thread of its own: an answer comes when the test lets it.
_THREADS = """{ __saved: ['AA:01'], __open: [],
  __later: work => new Promise(done => window.__api.__open.push(() => done(work()))),
  get_sync_candidates: () => { const now = JSON.stringify(['AA:01', 'AA:02'].map(address =>
    ({address, name: address, selected: window.__api.__saved.includes(address)})));
    return now; },
  set_sync_targets: text => window.__api.__later(() => {
    window.__api.__saved = JSON.parse(text).checked;
    return true; }),
}"""


@pytest.mark.asyncio
async def test_two_quick_flips_are_saved_one_after_the_other():
    """Each call holds the whole list, so the older one worked on last would win."""
    async with open_page(_THREADS) as page:
        await _sync_card(page)
        await eval_js(page, _FLIP, "AA:02")
        await wait_calls(page, "set_sync_targets", 1)
        await eval_js(page, _FLIP, "AA:01")
        # Whatever has been sent is worked on in the other order, until nothing is left.
        await eval_js(
            page,
            """async () => { const { __open } = window.__api;
                 while (__open.length) { __open.pop()(); for (let i = 0; i < 9; i++) await null; } }""",
        )
        assert await eval_js(page, _SWITCHES) == [False, True]
        assert await eval_js(page, "() => window.__api.__saved") == ["AA:02"]


@pytest.mark.asyncio
async def test_a_list_read_while_a_flip_is_saved_shows_the_flip():
    async with open_page(_THREADS, held_ms=1000) as page:  # the page's own reads by the clock stay away
        await eval_js(page, "() => window.updateSyncTargetList()")
        await _sync_card(page)
        await eval_js(page, _FLIP, "AA:02")
        await wait_calls(page, "set_sync_targets", 1)
        await eval_js(
            page,
            """async () => { const turn = async () => { for (let i = 0; i < 9; i++) await null; };
                 window.updateSyncTargetList(); await turn(); window.__api.__open.shift()(); await turn(); }""",
        )
        assert await eval_js(page, _SWITCHES) == [True, True]


@pytest.mark.asyncio
async def test_a_failed_sync_save_that_a_later_one_made_good_says_nothing():
    """Each save sends every switch, so only the newest answer counts."""
    async with open_page(_SYNC % "[false, true]") as page:
        await _sync_card(page)
        await eval_js(
            page,
            """() => { const [a, b] = document.querySelectorAll('#sync-targets-list input'); b.click(); a.click(); }""",
        )
        await wait_calls(page, "set_sync_targets", 2)
        # A round trip over the bridge after both answers.
        await eval_js(page, "() => window.pywebview.api.get_sync_candidates().then(() => {})")
        assert await eval_js(page, _SWITCHES) == [False, True]
        assert await eval_js(page, "() => window.__api.__saved") == [False, True]
        assert await eval_js(page, "() => !document.body.textContent.includes('was not changed')")


@pytest.mark.asyncio
async def test_an_address_that_is_none_is_refused_with_the_reason():
    api = """{ add_lan_device: () => '', get_last_lan_error: () => 'it is not an IPv4 address.',
      load_lan_devices: () => '[]' }"""
    async with open_page(api) as page:
        await eval_js(
            page,
            "() => { document.getElementById('lan-ip-input').value = 'abc'; "
            "document.getElementById('add-lan-btn').click(); }",
        )
        await wait_toast(page, "abc was not saved: it is not an IPv4 address.", kind="error")
        assert await eval_js(page, "() => document.getElementById('lan-ip-input').value") == "abc"


@pytest.mark.asyncio
async def test_a_saved_wi_fi_row_that_is_no_address_is_marked_and_not_offered():
    api = """{ load_lan_devices: () => JSON.stringify([
        {ip: 'abc', token_saved: true, unusable: true}, {ip: '192.0.2.7', token_saved: true}]) }"""
    async with open_page(api) as page:
        await forget_calls(page)
        await eval_js(page, "() => window.loadLanDevices()")
        await wait_js(page, "() => document.querySelectorAll('#lan-device-list tr button').length === 2")
        cells = "() => [...document.querySelectorAll('#lan-device-list tr')].map(r => r.children[1].textContent)"
        assert await eval_js(page, cells) == ["Not an IPv4 address", "Token saved"]
        await eval_js(page, "() => document.querySelector('#lan-device-list tr td').click()")
        assert await calls(page, "connect_single_device") == [], "there is nothing to connect to"
        assert await eval_js(
            page, "() => [window.isKnownTarget('LAN:abc'), window.isKnownTarget('LAN:192.0.2.7')]"
        ) == [
            False,
            True,
        ]
        # A panel added in Settings is offered in Routines without a restart.
        assert await calls(page, "get_sync_candidates")


# ── the style beside each panel ───────────────────────────────────────────────

SHELF, WIFI = "AA:02", "LAN:192.0.2.7"
#: The daemon's settings as the bridge answers from them: a style is a number, None when none is chosen.
_STYLES = """{ __refuse: false, __on: {'E9:DITOO': true, 'AA:02': false, 'LAN:192.0.2.7': true, 'AA:09': true},
  __style: {'E9:DITOO': 3, 'AA:02': 0, 'LAN:192.0.2.7': null, 'AA:09': 77},
  load_lan_devices: () => JSON.stringify([{ip: '192.0.2.7', token_saved: true}]),
  get_sync_candidates: () => JSON.stringify([['E9:DITOO', 'Desk'], ['AA:02', 'Shelf'],
      ['LAN:192.0.2.7', 'Wi-Fi: 192.0.2.7'], ['AA:09', 'Attic']].map(([address, name]) => ({address, name,
    selected: window.__api.__on[address], gallery_style: window.__api.__style[address] ?? 18,
    style_chosen: window.__api.__style[address] !== null}))),
  get_gallery_style: mac => window.__api.__style[mac] ?? 18,
  set_gallery_style: (mac, style) => {
    if (window.__api.__refuse) return false;
    window.__api.__style[mac] = style;
    return true; },
  fetch_gallery: () => '[]' }"""
_SHOWN = """() => [...document.querySelectorAll('#sync-targets-list .sync-device-row')].map(r =>
    [r.querySelector('.target-name').textContent, r.querySelector('.sync-row-style').textContent])"""
_PRESS = """(name) => {
    const b = document.querySelector(`#sync-targets-list button[aria-label="Change the style of ${name}"]`);
    b.focus(); b.click(); }"""
_PICKED = "() => document.querySelector('#gallery-classify-tabs .cat-btn.active').textContent"


async def _style_card(page):
    await eval_js(
        page,
        """(mac) => window.Divoom.onOwnedDevices({type: 'owned_devices', devices: [
               {address: mac, name: 'Desk', kind: 'clock', state: 'active'},
               {address: 'AA:02', name: 'Shelf', kind: 'clock', state: 'active'}]})""",
        PANEL,
    )
    await page.click('.nav-btn[data-tab="routines"]')
    await wait_js(page, "() => document.querySelectorAll('#sync-targets-list .sync-row-style').length === 4")
    await wait_js(page, "() => window.DivoomState.registeredLanDevices.length === 1")


@pytest.mark.asyncio
async def test_each_panel_of_the_card_says_its_style():
    async with open_page(_STYLES) as page:
        await _style_card(page)
        assert await eval_js(page, _SHOWN) == [
            ["Desk", "Cartoon"],
            ["Shelf", "New · Off"],
            ["Wi-Fi: 192.0.2.7", "Recommend · none chosen"],
            ["Attic", "Style 77"],
        ]
        await eval_js(page, _FLIP, PANEL)
        assert (await eval_js(page, _SHOWN))[0] == ["Desk", "Cartoon · Off"]
        sizes = """() => [...document.querySelectorAll('#sync-now-btn, #sync-targets-list button')]
            .map(b => Math.round(b.getBoundingClientRect().height))"""
        heights = await eval_js(page, sizes)
        assert len(heights) == 5 and len(set(heights)) == 1, heights


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mac", "name", "style"),
    [(SHELF, "Shelf", "New"), (WIFI, "Wi-Fi: 192.0.2.7", "Recommend"), (PANEL, "Desk", "Cartoon")],
)
async def test_change_opens_the_gallery_on_that_panel_and_its_style(mac, name, style):
    async with open_page(_STYLES) as page:
        await _style_card(page)
        await eval_js(page, _PRESS, name)
        await wait_js(page, "() => !!document.getElementById('gallery-container').offsetParent")
        await wait_js(page, f"() => window._activeDeviceMac() === '{mac}'")
        await wait_js(page, f"() => ({_PICKED})() === '{style}'")
        await wait_js(page, "() => document.activeElement === document.querySelector('.cat-btn.active')")
        assert await calls(page, "connect_single_device") == [], "a style needs no connection"
        await page.click(".cat-btn[data-style='40']")
        assert await wait_calls(page, "set_gallery_style", 1) == [["set_gallery_style", mac, 40]]
        await wait_js(page, f"() => ({_SHOWN})().some(([n, s]) => n === '{name}' && s.startsWith('AI'))")


@pytest.mark.asyncio
async def test_change_for_a_panel_the_page_cannot_select_says_so():
    """Else the next style picked would be stored for the panel selected before."""
    async with open_page(_STYLES) as page:
        await _style_card(page)
        await eval_js(page, _PRESS, "Attic")
        await wait_toast(page, "Attic is not in the list of panels. Scan under Settings first.", kind="error")
        assert await eval_js(page, "() => document.getElementById('gallery-container').offsetParent === null")


@pytest.mark.asyncio
async def test_the_gallery_shows_the_style_of_the_panel_selected():
    async with open_page(_STYLES) as page:
        await _style_card(page)
        await eval_js(page, "() => window.Divoom.onSelection({type: 'selection', mac: 'AA:02'})")
        await wait_js(page, f"() => ({_PICKED})() === 'New'")


@pytest.mark.asyncio
async def test_a_style_that_was_not_saved_goes_back_and_says_so():
    async with open_page(_STYLES) as page:
        await _style_card(page)
        await eval_js(page, _PRESS, "Desk")
        await wait_js(
            page, f"() => !!document.getElementById('gallery-container').offsetParent && ({_PICKED})() === 'Cartoon'"
        )
        await eval_js(page, "() => { window.__api.__refuse = true; }")
        await page.click(".cat-btn[data-style='40']")
        await wait_toast(page, "The style was not saved. Try again.", kind="error")
        await wait_js(page, f"() => ({_PICKED})() === 'Cartoon'")


@pytest.mark.asyncio
async def test_art_that_comes_late_is_not_shown_under_a_newer_style():
    async with open_page(_STYLES) as page:
        await _style_card(page)
        await eval_js(page, _PRESS, "Desk")
        await wait_js(page, "() => document.activeElement.classList.contains('cat-btn')")
        shown = await eval_js(
            page,
            """async () => { const open = {}, turn = async () => { for (let i = 0; i < 9; i++) await null; };
                 window.__api.fetch_gallery = style => new Promise(done => { open[style] = () => done(
                     JSON.stringify([{file_id: `a${style}`, name: `Art ${style}`, likes: 1}])); });
                 for (const style of [40, 5]) document.querySelector(`.cat-btn[data-style="${style}"]`).click();
                 for (const style of [5, 40]) { open[style](); await turn(); }
                 return [...document.querySelectorAll('.gallery-item h5')].map(h => h.textContent); }""",
        )
        assert shown == ["Art 5"]


@pytest.mark.asyncio
async def test_a_style_picked_while_the_panels_own_is_read_stays_picked():
    async with open_page(_STYLES) as page:
        await _style_card(page)
        await eval_js(page, _PRESS, "Desk")
        await wait_js(page, "() => document.activeElement.classList.contains('cat-btn')")
        await eval_js(
            page,
            """async () => { let answer; const turn = async () => { for (let i = 0; i < 9; i++) await null; };
                 window.__api.get_gallery_style = () => new Promise(done => { answer = () => done(0); });
                 window.Divoom.onSelection({type: 'selection', mac: 'AA:02'}); await turn();
                 document.querySelector(".cat-btn[data-style='40']").click(); answer(); await turn(); }""",
        )
        assert await eval_js(page, _PICKED) == "AI"
        assert await wait_calls(page, "set_gallery_style", 1) == [["set_gallery_style", SHELF, 40]]
