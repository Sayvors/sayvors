"""Capture ONLY the 'alert for a critical review' screen (EN + AR)."""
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


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        for locale in ("en", "ar"):
            ctx = b.new_context(viewport=VIEWPORT, device_scale_factor=2,
                                reduced_motion="reduce")
            ctx.add_init_script(
                "localStorage.setItem('sayvors-theme','light');"
                f"localStorage.setItem('sayvors.locale','{locale}');"
            )
            page = ctx.new_page()
            try:
                login(page)
                try:
                    t = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
                        "button", name="Skip & exit"
                    )
                    if t.count() > 0:
                        t.first.click(timeout=2000)
                except Exception:
                    pass
                page.goto(f"{WEB_URL}/dashboard", wait_until="domcontentloaded", timeout=60000)
                # Wait until the attention panel actually has its content
                # (not the "0 branches / No data yet" loading skeleton).
                try:
                    page.wait_for_function(
                        """() => {
                            const t = document.body.innerText || '';
                            const panel = document.querySelector('[aria-label="Needs attention"]');
                            return panel && /drafted replies|ردود مسودة/i.test(panel.innerText)
                                && !/No data yet|لا توجد بيانات بعد/i.test(t)
                                && !/Loading…/.test(t);
                        }""",
                        timeout=45000,
                    )
                except Exception:
                    pass
                page.wait_for_timeout(1500)
                # Expand the drafted-replies accordion via DOM click (robust
                # against overlay/animation timing), then move the mouse off
                # the cards so no hover highlight appears in the shot.
                try:
                    page.evaluate(
                        """() => {
                            const panel = document.querySelector('[aria-label="Needs attention"]');
                            if (!panel) return;
                            const btn = [...panel.querySelectorAll('button')].find(
                                b => /drafted replies|ردود مسودة/i.test(b.innerText || '')
                            );
                            if (btn && btn.getAttribute('aria-expanded') !== 'true') btn.click();
                        }"""
                    )
                    page.wait_for_timeout(2000)
                    page.mouse.move(700, 40)
                    page.wait_for_timeout(300)
                except Exception:
                    pass
                # The first-visit tour can (re)appear after load — dismiss it
                # right before the shot so it never covers the alert.
                for _ in range(3):
                    try:
                        skip = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
                            "button", name="Skip & exit"
                        )
                        if skip.count() > 0:
                            skip.first.click(timeout=2000)
                            page.wait_for_timeout(800)
                    except Exception:
                        pass
                try:
                    panel = page.get_by_label("Needs attention")
                    if panel.count() > 0:
                        panel.first.scroll_into_view_if_needed()
                        page.wait_for_timeout(800)
                except Exception:
                    pass
                path = OUT / f"critical-review-alert-{locale}.png"
                page.screenshot(path=str(path), full_page=False, type="png")
                print("saved", path)
            finally:
                ctx.close()
        b.close()


if __name__ == "__main__":
    main()
