import json
from playwright.sync_api import sync_playwright

WEB = "https://dev-web.sayvors.com"
EMAIL = "deck.demo@sayvors.com"
PW = "DeckDemo-Pass-2026!"

with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    ctx = b.new_context(viewport={"width": 1440, "height": 1000})
    ctx.add_init_script("localStorage.setItem('sayvors-theme','light');localStorage.setItem('sayvors.locale','en');")
    page = ctx.new_page()
    page.goto(f"{WEB}/login", wait_until="domcontentloaded", timeout=60000)
    page.locator("#email").wait_for(state="visible", timeout=60000)
    page.wait_for_function("""() => { const el=document.querySelector('#email'); return el && Object.keys(el).some(k=>k.startsWith('__reactFiber$')||k.startsWith('__reactProps$')); }""", timeout=60000)
    page.locator("#email").fill(EMAIL)
    page.locator("#password").fill(PW)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/dashboard", timeout=120000)
    page.goto(f"{WEB}/dashboard/benchmark/compare", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(6000)
    info = page.evaluate("""() => {
      const out = [];
      const all = document.querySelectorAll('*');
      for (const el of all) {
        const cs = getComputedStyle(el);
        if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 50) {
          out.push({tag: el.tagName, cls: (el.className||'').toString().slice(0,80), sh: el.scrollHeight, ch: el.clientHeight});
        }
      }
      return out.slice(0, 12);
    }""")
    print(json.dumps(info, indent=2))
    ctx.close(); b.close()