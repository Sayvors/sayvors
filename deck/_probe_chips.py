from playwright.sync_api import sync_playwright
import json

WEB = "https://dev-web.sayvors.com"
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    ctx = b.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=2, reduced_motion="reduce")
    ctx.add_init_script("localStorage.setItem('sayvors-theme','light');localStorage.setItem('sayvors.locale','ar');")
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
    page.wait_for_url("**/dashboard", timeout=180000)
    page.goto(WEB + "/dashboard/channels/inbox", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(5000)
    out = page.evaluate("""() => {
        const btns = [...document.querySelectorAll('button')].filter(b => /WhatsApp|Google/.test(b.innerText || ''));
        return btns.slice(0, 6).map(b => ({txt: b.innerText, title: b.getAttribute('title'), html: b.outerHTML.slice(0, 300)}));
    }""")
    print(json.dumps(out, indent=1, ensure_ascii=False))
    ctx.close()
    b.close()
