"""Check whether Facebook / Instagram appear in the demo UI surfaces used in the deck."""
from playwright.sync_api import sync_playwright
import re

WEB = "https://dev-web.sayvors.com"
PAGES = [
    ("dashboard", "/dashboard"),
    ("analytics", "/dashboard/analytics"),
    ("inbox", "/dashboard/channels/inbox"),
    ("compare", "/dashboard/benchmark/compare"),
    ("guard", "/dashboard/guard"),
]
TERMS = ["Facebook", "Instagram", "Messenger", "فيسبوك", "إنستغرام"]

with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    for loc in ("en", "ar"):
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
        ctx.add_init_script(f"localStorage.setItem('sayvors-theme','light');localStorage.setItem('sayvors.locale','{loc}');")
        page = ctx.new_page()
        page.goto(WEB + "/login", wait_until="domcontentloaded", timeout=60000)
        page.locator("#email").wait_for(state="visible", timeout=60000)
        page.wait_for_function(
            """() => { const el = document.querySelector('#email'); return el && Object.keys(el).some(k => k.startsWith('__reactFiber$') || k.startsWith('__reactProps$')); }""",
            timeout=60000,
        )
        page.locator("#email").fill("deck.demo@sayvors.com")
        page.locator("#password").fill("DeckDemo-Pass-2026!")
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url("**/dashboard", timeout=120000)
        print(f"--- locale {loc} ---")
        for name, path in PAGES:
            page.goto(WEB + path, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
            txt = page.evaluate("() => document.body.innerText")
            found = [t for t in TERMS if t in txt]
            print(f"  {name:10} -> {found if found else 'none'}")
        ctx.close()
    b.close()
