"""Smoke test: the page opens in a real browser and its main screens stand."""

from pathlib import Path

import pytest

from tests.support.browser import launch as launch_browser
from tests.support.browser import require_browser

INDEX_HTML = Path(__file__).resolve().parents[1] / "divoom_gui" / "web_ui" / "index.html"


@pytest.mark.asyncio
async def test_gallery_and_hot_channel_layouts_render_cleanly():
    """Smoke test: load index.html in headless Chromium, click the Gallery
    and Hot Channel tabs, and assert the right layout elements exist."""
    require_browser()
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await launch_browser(p)
        page = await browser.new_page()
        await page.goto(f"file://{INDEX_HTML}")
        await page.wait_for_load_state("domcontentloaded")

        # R39+: Gallery + Hot Channel are sub-tabs of the Pixel Art section.
        await page.click('.nav-btn[data-tab="pixel-art"]')
        await page.wait_for_selector("#pixel-art.active")

        # ── Gallery sub-tab ──
        await page.click('[data-pixel-tab="pixel-gallery"]')
        await page.wait_for_selector("#pixel-gallery.active")
        assert await page.locator("#gallery-classify-tabs").count() == 1, "Gallery sub-tab should have classify tabs."
        assert await page.locator("#gallery-container").count() == 1, (
            "Gallery sub-tab should have the gallery container."
        )

        # ── Hot Channel sub-tab ──
        await page.click('[data-pixel-tab="pixel-hot-channel"]')
        await page.wait_for_selector("#pixel-hot-channel.active")
        assert await page.locator("#hot-update-btn").count() == 1, "Hot Channel sub-tab should have the update button."
        assert await page.locator("#hot-preview-list").count() == 1, "Hot Channel sub-tab should have the preview list."

        # The appbar volume slider must still exist.
        assert await page.locator("#appbar-volume-slider").count() == 1, (
            "appbar-volume-slider not found in the rendered DOM"
        )
        # And the Control Panel must have the Scoreboard tab.
        await page.click('[data-tab="control-panel"]')
        await page.wait_for_selector("#control-panel.active")
        assert await page.locator('.tab-btn[data-channel="scoreboard"]').count() == 1, (
            "Scoreboard tab-btn not found in Control Panel"
        )

        await browser.close()
