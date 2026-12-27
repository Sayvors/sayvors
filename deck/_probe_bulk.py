from playwright.sync_api import sync_playwright

WEB = "https://dev-web.sayvors.com"
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    ctx = b.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=2, reduced_motion="reduce")
    ctx.add_init_script("localStorage.setItem('sayvors-theme','light');localStorage.setItem('sayvors.locale','en');")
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
    page.goto(WEB + "/dashboard/locations", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(6000)
    # Select the "All branches" option
    sel = page.locator("select").first
    opts = sel.locator("option").evaluate_all("els => els.map(e => ({v: e.value, t: e.innerText}))")
    print("options:", opts)
    sel.select_option("__all__")
    page.wait_for_timeout(3000)
    page.screenshot(path="D:/code/sayvors/deck/final_screens/_probe_bulk.png", full_page=False, type="png")
    print("saved")
    ctx.close()
    b.close()
