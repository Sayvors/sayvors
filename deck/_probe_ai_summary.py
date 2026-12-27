from playwright.sync_api import sync_playwright
import json

WEB = "https://dev-web.sayvors.com"
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    ctx = b.new_context(viewport={"width": 1440, "height": 1000})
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
    out = page.evaluate("""async () => {
        const ch = await (await fetch('/api/v1/channels?limit=100', {credentials:'include'})).json();
        const ids = (ch.channels || []).filter(c => c.platform === 'google_reviews').map(c => 'own:' + c.id);
        const r = await fetch('/api/v1/benchmark/ai-summary', {
            method: 'POST', credentials: 'include',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': (document.cookie.match(/csrf_token=([^;]+)/)||[])[1] || ''},
            body: JSON.stringify({subjects: ids.slice(0, 3), lang: 'ar'})
        });
        return {status: r.status, body: await r.text()};
    }""")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    ctx.close()
    b.close()
