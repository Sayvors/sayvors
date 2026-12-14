"""HTML -> PDF through headless Chromium, best effort.

PDF output is a nicety, not the product: Chromium is a large browser and the
API image does not ship it by default. When it is unavailable the report still
exists as HTML (downloadable and printable), and the caller records that
honestly instead of failing the whole report.
"""
from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)


def _render_sync(html: str) -> bytes:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            return page.pdf(
                format="A4",
                print_background=True,
                margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
            )
        finally:
            browser.close()


async def render_pdf(html: str) -> bytes | None:
    """The PDF bytes, or None when no browser is available."""
    try:
        # Playwright's sync API blocks; keep it off the event loop.
        return await asyncio.to_thread(_render_sync, html)
    except Exception as e:  # noqa: BLE001 - HTML remains the complete report
        logger.warning("PDF rendering unavailable, keeping HTML: %s", e)
        return None
