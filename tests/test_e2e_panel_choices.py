"""A panel choice that was not kept is said, and shown as it is (DV.PANELCHOICES).

The Routines card ignored a refused save, so its switch showed a panel the push never went to;
Settings took any text for a Wi-Fi panel's address. Playwright runs the real page (naming playwright here
puts this file on the shared browser's event loop).
"""

from __future__ import annotations

import json

import pytest

from tests.support.browser import eval_js, wait_js, wait_toast
from tests.support.web_ui_page import calls, forget_calls, open_page, wait_calls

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
