from playwright.sync_api import sync_playwright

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
    page.wait_for_url("**/dashboard", timeout=120000)
    page.wait_for_timeout(6000)
    panel = page.get_by_label("Needs attention")
    if panel.count() > 0:
        panel.first.screenshot(path="D:/code/sayvors/deck/final_screens/_crop_ar_attention.png")
        print("cropped")
        # dump the computed styles + text of the row spans
        info = page.evaluate("""() => {
            const p = document.querySelector('[aria-label="Needs attention"]');
            if (!p) return null;
            const rows = [...p.querySelectorAll('button')].slice(0, 2).map(b => {
                const cs = getComputedStyle(b);
                return {text: b.innerText, textAlign: cs.textAlign, direction: cs.direction};
            });
            const spans = [...p.querySelectorAll('span.block.truncate')].slice(0, 4).map(s => {
                const cs = getComputedStyle(s);
                return {text: s.innerText, textAlign: cs.textAlign, dir: cs.direction, unicodeBidi: cs.unicodeBidi};
            });
            return {htmlDir: document.documentElement.dir, rows, spans};
        }""")
        import json
        print(json.dumps(info, indent=2, ensure_ascii=False))
    ctx.close()
    b.close()
