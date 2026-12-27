"""Capture ONLY the 'review + AI-drafted reply' screen into a new folder (EN + AR)."""
import os, re, sys
from pathlib import Path

WEB_URL = os.environ.get("DECK_WEB_URL", "https://dev-web.sayvors.com")
EMAIL = "deck.demo@sayvors.com"
PASSWORD = "DeckDemo-Pass-2026!"
OUT = Path(__file__).resolve().parent / "final_screens"
VIEWPORT = {"width": 1440, "height": 1000}


def login(page):
    page.goto(f"{WEB_URL}/login", wait_until="domcontentloaded", timeout=60000)
    page.locator("#email").wait_for(state="visible", timeout=60000)
    page.wait_for_function(
        """() => { const el=document.querySelector('#email'); return el && Object.keys(el).some(k=>k.startsWith('__reactFiber$')||k.startsWith('__reactProps$')); }""",
        timeout=60000,
    )
    page.locator("#email").fill(EMAIL)
    page.locator("#password").fill(PASSWORD)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(re.compile(r"/dashboard"), timeout=120000)
    page.wait_for_load_state("domcontentloaded")


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        for locale in ("en", "ar"):
            ctx = b.new_context(viewport=VIEWPORT, device_scale_factor=2)
            ctx.add_init_script(
                "localStorage.setItem('sayvors-theme','light');"
                f"localStorage.setItem('sayvors.locale','{locale}');"
            )
            page = ctx.new_page()
            try:
                login(page)
                # dismiss onboarding tour if shown
                try:
                    t = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
                        "button", name="Skip & exit"
                    )
                    t.wait_for(state="visible", timeout=3000)
                    t.click()
                except Exception:
                    pass
                page.goto(f"{WEB_URL}/dashboard/reviews?tab=need_approval",
                          wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_selector("article textarea", timeout=25000)
                except Exception:
                    pass
                try:
                    page.wait_for_load_state("networkidle", timeout=20000)
                except Exception:
                    pass
                page.wait_for_timeout(3000)
                path = OUT / f"review-with-drafted-reply-{locale}.png"
                page.screenshot(path=str(path), full_page=False, type="png")
                print("saved", path)
            finally:
                ctx.close()
        b.close()


if __name__ == "__main__":
    main()
