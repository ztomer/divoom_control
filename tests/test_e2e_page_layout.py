"""How the page is laid out, read from the laid-out page: positions, sizes and
computed colours, not the text of its style sheets.

Playwright runs the real page: ``tests/support/web_ui_page.py`` opens it (naming
playwright here is what puts this file on the shared browser's event loop).
"""

from __future__ import annotations

import pytest

from tests.support.browser import eval_js, wait_js
from tests.support.web_ui_page import open_page

_TAB_ROWS = {
    "Channels": ".nav-btn[data-tab='control-panel']",
    "Pixel Art": ".nav-btn[data-tab='pixel-art']",
    "Schedule": ".nav-btn[data-tab='routines']",
    "Settings": ".appbar-gear[data-tab='settings']",
}

# The tab pane on show: its box, its row's box, the first block shown after it,
# its colours, and each tab drawn in it.
_TAB_PANE = """() => {
    const shown = e => e.getClientRects().length > 0;
    const box = e => { const b = e.getBoundingClientRect(); return {x: b.x, y: b.y, w: b.width, h: b.height}; };
    const pane = [...document.querySelectorAll('.tabs-section')].filter(shown);
    const row = pane[0].querySelector('.tabs-row');
    let next = pane[0].nextElementSibling;
    while (next && !shown(next)) next = next.nextElementSibling;
    const style = getComputedStyle(pane[0]);
    return {
        panes: pane.length, pane: box(pane[0]), row: box(row), next: box(next),
        look: [style.backgroundColor, style.borderTopColor, style.borderTopWidth, style.padding],
        tabs: [...row.querySelectorAll('.tab-btn')].filter(shown).map(b => {
            const c = getComputedStyle(b), icon = b.querySelector('.tab-icon');
            return {box: box(b), active: b.classList.contains('active'),
                    look: [c.color, c.backgroundColor, c.borderTopColor],
                    icon: icon && [icon.getBoundingClientRect().width, icon.getBoundingClientRect().height]};
        }),
    };
}"""


@pytest.mark.asyncio
async def test_every_tab_row_is_the_same_centred_pane():
    async with open_page() as page:
        panes = {}
        for name, button in _TAB_ROWS.items():
            await page.click(button)
            panes[name] = await eval_js(page, _TAB_PANE)

    for name, seen in panes.items():
        pane, row, following, tabs = seen["pane"], seen["row"], seen["next"], seen["tabs"]
        assert seen["panes"] == 1, name
        assert len(tabs) >= 3, name
        assert abs((row["x"] + row["w"] / 2) - (pane["x"] + pane["w"] / 2)) < 1, f"{name}: the row is centred"
        assert row["w"] < pane["w"] * 0.7, f"{name}: the row is as wide as its tabs, not the window"
        assert {tab["box"]["y"] for tab in tabs} == {tabs[0]["box"]["y"]}, f"{name}: one line of tabs"
        assert pane["h"] < 2 * tabs[0]["box"]["h"], f"{name}: the pane is as high as its row"
        assert following["y"] >= pane["y"] + pane["h"], f"{name}: the content is below the pane, not inside it"
        assert all(tab["icon"] == [14, 14] for tab in tabs), f"{name}: every tab draws its icon"
        assert [tab["active"] for tab in tabs].count(True) == 1, name
        active = next(tab["look"] for tab in tabs if tab["active"])
        rest = {tuple(tab["look"]) for tab in tabs if not tab["active"]}
        assert len(rest) == 1, name
        assert all(a != b for a, b in zip(active, rest.pop(), strict=True)), f"{name}: text, fill and edge all differ"

    def same(what):
        return len({str(what(seen)) for seen in panes.values()}) == 1

    assert same(lambda seen: seen["look"]), "one pane style on every screen"
    gaps = {name: seen["next"]["y"] - seen["pane"]["y"] - seen["pane"]["h"] for name, seen in panes.items()}
    assert max(gaps.values()) - min(gaps.values()) < 1, f"one gap below it: {gaps}"
    assert same(lambda seen: next(tab["look"] for tab in seen["tabs"] if tab["active"])), "one look for the open tab"


@pytest.mark.asyncio
async def test_the_gallery_is_one_wide_column_of_small_tiles():
    async with open_page() as page:
        await page.click(".nav-btn[data-tab='pixel-art']")
        await page.click("[data-pixel-tab='pixel-gallery']")
        widths = await eval_js(
            page,
            """() => { const grid = document.getElementById('gallery-container');
                grid.innerHTML = '<div class="gallery-item"></div>'.repeat(40);
                const w = e => e.getBoundingClientRect().width;
                return {page: w(document.getElementById('pixel-gallery')), card: w(grid.closest('.glass-card')),
                        tiles: [...grid.children].map(w)}; }""",
        )
        assert widths["card"] == widths["page"], f"no second card stands beside the gallery: {widths}"
        assert {round(tile) for tile in widths["tiles"]} == {128}, "the size of a Hot Channel thumbnail"


@pytest.mark.asyncio
async def test_the_push_button_stays_in_sight_while_the_art_library_scrolls():
    async with open_page(viewport=(1280, 720)) as page:
        await page.click(".nav-btn[data-tab='pixel-art']")
        seen = await eval_js(
            page,
            """() => { const grid = document.getElementById('custom-art-cache-grid');
                grid.innerHTML = '<div style="height:90px">art</div>'.repeat(200);
                grid.scrollTop = 500;
                const at = id => document.getElementById(id).getBoundingClientRect();
                const push = at('push-custom-art-btn'), art = at('custom-art-cache-grid');
                const slots = at('custom-art-slot-grid');
                return {scrolled: grid.scrollTop, slots: slots.bottom <= art.top, below: push.top >= art.bottom,
                        inside: push.bottom <= innerHeight, height: push.height}; }""",
        )
        assert seen["scrolled"] == 500, "the library scrolls by itself"
        assert seen["slots"] and seen["below"] and seen["inside"], seen
        assert seen["height"] > 25, "and it is not squeezed to make room"


@pytest.mark.asyncio
async def test_device_settings_is_one_pane_that_ends_in_the_danger_zone():
    async with open_page() as page:
        await page.click(".nav-btn[data-tab='device-settings']")
        await wait_js(page, "() => document.getElementById('factory-reset-btn').getClientRects().length > 0")
        seen = await eval_js(
            page,
            """() => { const pane = document.getElementById('device-settings');
                const reset = document.getElementById('factory-reset-btn'), zone = reset.closest('.danger-card');
                const top = e => e.getBoundingClientRect().top, style = getComputedStyle(zone);
                const others = [...pane.querySelectorAll('button, input, select')].filter(e => !zone.contains(e));
                return {cards: pane.querySelectorAll('.glass-card').length, title: zone.innerText.split('\\n')[0],
                        width: style.borderTopWidth, edge: style.borderTopColor.match(/\\d+/g).map(Number),
                        last: others.length > 5 && others.every(e => top(e) < top(zone))}; }""",
        )
        assert seen["cards"] == 1
        assert seen["title"].lower() == "danger zone"
        assert seen["last"], "nothing stands below the one action that cannot be undone"
        red, green, blue = seen["edge"][:3]
        assert seen["width"] == "1px", seen
        assert red > 2 * green and red > 2 * blue, f"a red edge: {seen}"


@pytest.mark.asyncio
async def test_the_blue_score_stands_above_the_red_one():
    async with open_page() as page:
        await page.click(".tab-btn[data-channel='scoreboard']")
        await wait_js(page, "() => document.getElementById('scoreboard-red').getClientRects().length > 0")
        blue, red = await eval_js(
            page,
            """() => ['blue', 'red'].map(c => {
                const b = document.getElementById(`scoreboard-${c}`).getBoundingClientRect();
                return [b.top, b.bottom]; })""",
        )
        assert blue[1] <= red[0], "as the panel draws them"


@pytest.mark.asyncio
async def test_the_title_bar_drags_the_window_and_its_controls_do_not():
    """pywebview moves the window on a mousedown that reaches ``<body>`` from
    inside a ``.pywebview-drag-region`` (its ``js/customize.js``)."""
    async with open_page() as page:
        drags = await eval_js(
            page,
            """() => { let drag = null;
                document.body.addEventListener('mousedown', e => {
                    drag = !!e.target.closest('.pywebview-drag-region'); });
                const press = el => { drag = false;
                    el.dispatchEvent(new MouseEvent('mousedown', {bubbles: true})); return drag; };
                const bar = document.querySelector('header');
                return {empty: press(bar.querySelector('.appbar-drag-spacer')), bar: press(bar),
                        buttons: [...bar.querySelectorAll('button')].filter(press).map(b => b.id || b.className)}; }""",
        )
        assert drags["empty"] and drags["bar"]
        assert drags["buttons"] == [], "a press on a control is the control's"
