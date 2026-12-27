"""Capture the two requested Arabic screens: Analytics (overview) + Benchmark compare."""
from playwright.sync_api import sync_playwright
import asyncio, sys, os, re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "services" / "api"))

WEB = "https://dev-web.sayvors.com"
OUT = REPO / "deck" / "final_screens"
VIEWPORT = {"width": 1440, "height": 1000}


def login(page):
    page.goto(f"{WEB}/login", wait_until="domcontentloaded", timeout=60000)
    page.locator("#email").wait_for(state="visible", timeout=60000)
    page.wait_for_function(
        """() => { const el=document.querySelector('#email'); return el && Object.keys(el).some(k=>k.startsWith('__reactFiber$')||k.startsWith('__reactProps$')); }""",
        timeout=60000,
    )
    page.locator("#email").fill("deck.demo@sayvors.com")
    page.locator("#password").fill("DeckDemo-Pass-2026!")
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(re.compile(r"/dashboard"), timeout=120000)
    page.wait_for_load_state("domcontentloaded")


def main():
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(viewport=VIEWPORT, device_scale_factor=2, reduced_motion="reduce")
        ctx.add_init_script("localStorage.setItem('sayvors-theme','light');localStorage.setItem('sayvors.locale','ar');")
        page = ctx.new_page()
        try:
            login(page)
            try:
                t = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role("button", name="Skip & exit")
                if t.count() > 0:
                    t.first.click(timeout=2000)
            except Exception:
                pass

            # Analytics — scroll to Location league + One thing that changed
            page.goto(f"{WEB}/dashboard/analytics", wait_until="domcontentloaded", timeout=60000)
            try:
                page.wait_for_load_state("networkidle", timeout=30000)
            except Exception:
                pass
            page.wait_for_timeout(4000)
            # Dismiss the first-visit tour which can appear after data loads.
            for _ in range(3):
                try:
                    skip = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role("button", name="Skip & exit")
                    if skip.count() > 0:
                        skip.first.click(timeout=2000)
                        page.wait_for_timeout(800)
                except Exception:
                    pass
            page.evaluate("""() => {
                const el = document.querySelector('.team-ui.overflow-y-auto')
                    || [...document.querySelectorAll('*')].find(e => getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
                if (!el) return;
                const lg = [...el.querySelectorAll('*')].find(n => /ترتيب المواقع|Location league/i.test(n.textContent || '') && n.children.length === 0);
                if (lg) { const box = lg.getBoundingClientRect(); const host = el.getBoundingClientRect(); el.scrollTop += (box.top - host.top) - 300; }
                else { el.scrollTop = 640; }
            }""")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "dashboard-branches-ar.png"), full_page=False, type="png")
            print("saved analytics-ar")

            # Benchmark compare — comparison table
            out = page.evaluate("""async () => {
                const ch = await (await fetch('/api/v1/channels?limit=100', {credentials:'include'})).json();
                return (ch.channels || []).filter(c => c.platform === 'google_reviews').map(c => c.id);
            }""")
            ids = out or []
            url = f"{WEB}/dashboard/benchmark/compare"
            if len(ids) >= 2:
                qs = f"?main=own:{ids[0]}"
                for cid in ids[1:3]:
                    qs += f"&vs=own:{cid}"
                url += qs
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            try:
                page.wait_for_load_state("networkidle", timeout=40000)
            except Exception:
                pass
            page.wait_for_timeout(4500)
            for _ in range(3):
                try:
                    skip = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role("button", name="Skip & exit")
                    if skip.count() > 0:
                        skip.first.click(timeout=2000)
                        page.wait_for_timeout(800)
                except Exception:
                    pass
            page.evaluate("""() => {
                const el = [...document.querySelectorAll('*')].find(e => getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
                if (!el) return;
                const h = [...el.querySelectorAll('h2, h3, p, div, span')].find(n => /ما الذي تغيّر|What changed/i.test(n.textContent || '') && n.children.length === 0);
                if (h) { const box = h.getBoundingClientRect(); const host = el.getBoundingClientRect(); el.scrollTop += (box.top - host.top) - 150; }
                else { el.scrollTop = 1180; }
            }""")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "branch-compare-report-ar.png"), full_page=False, type="png")
            print("saved compare-ar")
        finally:
            ctx.close()
        b.close()


if __name__ == "__main__":
    main()
