"""Capture the Guard -> Brand protection screen (EN + AR)."""
import os, re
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


def dismiss_tour(page):
    try:
        t = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
            "button", name="Skip & exit"
        )
        t.wait_for(state="visible", timeout=2500)
        t.click()
    except Exception:
        pass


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
                dismiss_tour(page)
                page.goto(f"{WEB_URL}/dashboard/guard?tab=brand",
                          wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_load_state("networkidle", timeout=45000)
                except Exception:
                    pass
                # Wait until the brand payload has actually rendered (the tab
                # shows a "Loading brand protection" splash until then).
                try:
                    page.wait_for_function(
                        """() => {
                            const t = document.body.innerText || '';
                            const loading = /Loading brand protection|جارٍ تحميل حماية النشاط/.test(t);
                            return !loading && /Official branches|الفروع الرسمية|OPEN FAKE|قوائم مزيّفة|مزيفة/i.test(t);
                        }""",
                        timeout=45000,
                    )
                except Exception:
                    pass
                page.wait_for_timeout(2500)
                dismiss_tour(page)
                # Hide the "Google Places API is not configured" amber notice
                # and the fallback line so the slide stays clean.
                page.evaluate(
                    """() => {
                        const hide = (n) => { if (n && n.parentElement) n.parentElement.style.display = 'none'; };
                        for (const el of document.querySelectorAll('p')) {
                            const t = (el.textContent || '');
                            if (/GOOGLE_PLACES_API_KEY|Google Places API|واجهة Google Places|بديل تقدير Google Maps|free Google Maps estimate/i.test(t)) {
                                el.style.display = 'none';
                            }
                        }
                    }"""
                )
                page.wait_for_timeout(600)
                page.screenshot(path=str(OUT / f"guard-brand-protection-{locale}.png"),
                                full_page=False, type="png")
                print("saved", locale)
            finally:
                ctx.close()
        b.close()


if __name__ == "__main__":
    main()
