"""HTML -> PDF through headless Chromium, and a PDF page -> PNG preview.

PDF output is a nicety, not the product: Chromium is a large browser and the
API image may not ship it. When it is unavailable the report still exists as
HTML (downloadable and printable), and the caller records that honestly
instead of failing the whole report. The preview uses pypdfium2 (already a
dependency), so it works even where Chromium does not.
"""
from __future__ import annotations

import asyncio
import io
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


def first_page_png(pdf_bytes: bytes, *, width: int = 640) -> bytes | None:
    """Page 1 of a stored report as a PNG (the archive card thumbnail).

    None when it cannot be rendered - the card then shows the branded
    placeholder, never a broken image.
    """
    try:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(pdf_bytes)
        page = document[0]
        scale = max(0.2, width / float(page.get_width()))
        image = page.render(scale=scale).to_pil()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception as e:  # noqa: BLE001 - a preview is never the product
        logger.warning("Report preview render failed: %s", e)
        return None
