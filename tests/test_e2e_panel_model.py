"""E2E -- "Which model is it?" is asked where the owner can answer it (DV.PANELREGISTRY).

A panel whose name tells no model is refused pixel art, because nobody knows its size. The
question stands on its deck and over the Pixel Art tab, one choice answers it, and a panel
whose name told its model is not asked about. The last test runs the page's own two calls
through the real bridge and a real daemon, with a practice panel.

Skipped if playwright or a browser isn't installed (runs with --run-browser).
"""

from __future__ import annotations

import contextlib
import json

import pytest

from tests.support.browser import eval_js, wait_js, wait_toast
from tests.support.web_ui_page import PANEL, calls, forget_calls, open_page, wait_calls
from tests.test_e2e_wall_previews import _bridge, stack  # noqa: F401 -- the fixture

MODELS = [
    {"model": "DitooPlus", "name": "Ditoo-Plus", "width": 16, "height": 16},
    {"model": "Pixoo64Wifi", "name": "Pixoo64", "width": 64, "height": 64},
]
#: A daemon that keeps the answer: what `get_panels` says next is what was chosen.
_API = """(() => {
  const models = %MODELS%, facts = {mac: '%PANEL%', connected: true, selected: true};
  window.__say = (model, source) => {
    const m = models.find(x => x.model === model) || {};
    const width = m.width ?? null, height = m.height ?? null;
    Object.assign(facts, {model: model || null, width, height, model_source: source});
  };
  window.__say(%FIRST%);
  window.__refusal = null;
  window.__noModels = null;
  return {
    get_panels: () => JSON.stringify({ok: true, panels: [facts]}),
    get_panel_models: () => JSON.stringify(window.__noModels || {ok: true, models}),
    set_panel_model: (mac, model) => {
      if (window.__refusal) return JSON.stringify({ok: false, error: window.__refusal});
      window.__say(model, model ? 'owner' : 'unknown');
      return JSON.stringify({ok: true, error: null});
    },
    fetch_gallery: () => JSON.stringify([]),
  };
})()""".replace("%MODELS%", json.dumps(MODELS)).replace("%PANEL%", PANEL)

#: A practice panel whose name tells no model, for the real daemon.
KITCHEN = "CC:00:00:00:00:03"
DECK, ART = "#deck-panel-model", "#art-panel-model"


def _api(model=None, source="unknown"):
    return _API.replace("%FIRST%", f"{json.dumps(model)}, {json.dumps(source)}")


@contextlib.asynccontextmanager
async def _page(model=None, source="unknown", **page_options):
    async with open_page(_api(model, source), **page_options) as page:
        await _say(page, model, source)
        yield page


async def _say(page, model, source):
    await eval_js(page, "([m, s]) => { window.__say(m, s); return window.refreshPanelFacts(); }", [model, source])
    await wait_js(
        page,
        f"() => window.DivoomState.discoveredDevices[0].modelSource === '{source}'"
        " && !document.querySelector('.panel-model:not([hidden]) select[disabled]')",
    )


async def _open_art(page, sub="pixel-custom-art"):
    await page.click(".nav-btn[data-tab='pixel-art']")
    await page.click(f".tab-btn[data-pixel-tab='{sub}']")


async def _text(page, selector):
    return await eval_js(page, "(s) => document.querySelector(s).innerText.trim()", selector)


async def _faults(page):
    """The messages the page raised as errors."""
    return await eval_js(page, "() => window.__divoomToasts.filter(t => t.type === 'error').map(t => t.message)")


async def test_one_choice_answers_the_question_and_gives_the_panel_its_size():
    async with _page() as page:
        assert "Which model is it?" in await _text(page, DECK)
        options = await eval_js(page, f"() => [...document.querySelectorAll('{DECK} option')].map(o => o.text)")
        assert options == [
            "Choose…",
            "Ditoo-Plus · 16\N{MULTIPLICATION SIGN}16",
            "Pixoo64 · 64\N{MULTIPLICATION SIGN}64",
        ]
        await page.select_option(f"{DECK} select", "Pixoo64Wifi")
        assert await wait_calls(page, "set_panel_model", 1) == [["set_panel_model", PANEL, "Pixoo64Wifi"]]
        await wait_js(page, f"() => window.panelPixels('{PANEL}') === 64")
        # The answer stays, says whose it is, and is changed or taken back there.
        assert "as you said" in await _text(page, DECK)
        assert await eval_js(page, f"() => document.querySelector('{DECK} select').value") == "Pixoo64Wifi"
        await page.select_option(f"{DECK} select", "")
        assert (await wait_calls(page, "set_panel_model", 2))[1] == ["set_panel_model", PANEL, None]
        await wait_js(page, f"() => document.querySelector('{DECK}').innerText.includes('Which model is it?')")


async def test_a_panel_whose_name_told_its_model_is_not_asked_about():
    async with _page("DitooPlus", "name") as page:
        await _open_art(page)
        assert not await page.is_visible(DECK) and not await page.is_visible(ART)
        assert await calls(page, "get_panel_models") == []


async def test_the_question_stands_over_the_art_it_holds_back_and_the_answer_brings_it():
    async with _page() as page:
        await forget_calls(page)
        await _open_art(page, "pixel-gallery")
        assert "Which model is Desk?" in await _text(page, ART)
        note = "#pixel-gallery .gallery-asks-model"
        await page.wait_for_selector(note)
        assert await calls(page, "fetch_gallery") == []
        # A step to take is no fault: nothing on the page wears the alarm colour.
        assert await _faults(page) == []
        await page.select_option(f"{ART} select", "Pixoo64Wifi")
        fetched = await wait_calls(page, "fetch_gallery", 1)
        assert (fetched[0][2], fetched[0][4]) == (64, PANEL)
        assert not await page.is_visible(ART) and await page.locator(note).count() == 0
        # Known no longer, by whoever says so: it is asked again, art or not.
        await _say(page, None, "unknown")
        await page.wait_for_selector(note)
        # A fetch that was under way when the model went is refused; the question answers it.
        await eval_js(page, "() => window.onGalleryFetchError(18, 16, false, 'Which model is it?')")
        assert await _faults(page) == []


async def test_a_page_of_art_is_not_pushed_before_the_model_is_chosen():
    async with _page() as page:
        await _open_art(page)
        await page.click("#push-custom-art-btn")
        assert await eval_js(page, f"() => document.activeElement === document.querySelector('{ART} select')")
        await wait_toast(page, "Choose the panel's model first", kind="info")
        await _say(page, "Pixoo64Wifi", "owner")
        await page.click("#push-custom-art-btn")
        await wait_toast(page, "Fill at least one slot first")


async def test_an_answer_that_was_not_kept_says_why_and_the_question_stays():
    async with _page() as page:
        await eval_js(page, "() => { window.__refusal = 'the disk is full'; }")
        await page.select_option(f"{DECK} select", "Pixoo64Wifi")
        await wait_toast(page, "the disk is full", kind="error")
        await wait_js(page, f"() => document.querySelector('{DECK} select').value === ''")
        assert "Which model is it?" in await _text(page, DECK)


async def test_a_list_that_cannot_be_read_says_so_and_is_read_again():
    api = _api().replace("window.__noModels = null", "window.__noModels = {ok: false, error: 'no answer'}")
    async with open_page(api) as page:
        await wait_js(
            page, f"() => document.querySelector('{DECK}').innerText.includes('could not be listed: no answer')"
        )
        assert await page.is_disabled(f"{DECK} select")
        await eval_js(page, "() => { window.__noModels = null; return window.refreshPanelFacts(); }")
        await wait_js(page, f"() => !document.querySelector('{DECK} select').disabled")
        assert "could not be listed" not in await _text(page, DECK)


@pytest.mark.parametrize(("model", "source"), [(None, "unknown"), ("Pixoo64Wifi", "owner")])
async def test_the_deck_with_the_question_fits_the_window_the_app_opens(model, source):
    async with _page(model, source, viewport=(1080, 768)) as page:
        assert await page.is_visible(DECK)
        deck = await eval_js(
            page,
            "() => { const r = document.getElementById('sidebar-device-deck').getBoundingClientRect();"
            " return [r.top, r.bottom]; }",
        )
        assert deck[1] <= 768, deck
        # Lower than that, its last row can be scrolled to.
        await page.set_viewport_size({"width": 1080, "height": 500})
        await page.locator("#appbar-volume-slider").scroll_into_view_if_needed()
        low = await eval_js(
            page, "() => document.getElementById('appbar-volume-slider').getBoundingClientRect().bottom"
        )
        assert low <= 500


def test_the_answer_goes_through_the_bridge_to_the_daemon_and_back(stack):  # noqa: F811
    reply = stack.client.send_command("connect", {"mock": True, "mac": KITCHEN, "name": "Kitchen"})
    assert reply.get("success") is True, reply

    def panel():
        return next(p for p in json.loads(_bridge(stack, "get_panels"))["panels"] if p["mac"] == KITCHEN)

    assert (panel()["model_source"], panel()["width"]) == ("unknown", None)
    listed = json.loads(_bridge(stack, "get_panel_models"))
    assert {"model": "Pixoo64Wifi", "name": "Pixoo64", "width": 64, "height": 64} in listed["models"]
    assert json.loads(_bridge(stack, "set_panel_model", KITCHEN, "Pixoo64Wifi")) == {"ok": True, "error": None}
    assert (panel()["model_source"], panel()["width"]) == ("owner", 64)
    refused = json.loads(_bridge(stack, "set_panel_model", KITCHEN, "Pixoo128"))
    assert refused["ok"] is False and "Pixoo128" in refused["error"]
    assert json.loads(_bridge(stack, "set_panel_model", KITCHEN, None))["ok"] is True
    assert (panel()["model_source"], panel()["width"]) == ("unknown", None)
