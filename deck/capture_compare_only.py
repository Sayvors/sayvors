"""Capture ONLY the 'report comparing branches' screen (EN + AR)."""
import asyncio, os, re, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "services" / "api"))

WEB_URL = os.environ.get("DECK_WEB_URL", "https://dev-web.sayvors.com")
EMAIL = "deck.demo@sayvors.com"
PASSWORD = "DeckDemo-Pass-2026!"
OUT = REPO / "deck" / "final_screens"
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


def channel_ids():
    from app.database import async_session
    from app.modules.channels.models import Channel
    from app.modules.users.models import User
    from sqlalchemy import select

    async def _q():
        async with async_session() as db:
            u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
            rows = (await db.execute(
                select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
            )).scalars().all()
            return [r.id for r in rows]
    return asyncio.run(_q())


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    ids = channel_ids()
    print("channel ids:", ids)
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
                try:
                    t = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
                        "button", name="Skip & exit"
                    )
                    t.wait_for(state="visible", timeout=3000)
                    t.click()
                except Exception:
                    pass
                url = f"{WEB_URL}/dashboard/benchmark/compare"
                if len(ids) >= 2:
                    qs = f"?main=own:{ids[0]}"
                    for cid in ids[1:3]:
                        qs += f"&vs=own:{cid}"
                    url += qs
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_load_state("networkidle", timeout=35000)
                except Exception:
                    pass
                page.wait_for_timeout(4000)
                # Scroll the inner scroll container to the comparison tables
                # ("What changed · last 90 days").
                page.evaluate(
                    """() => {
                        const el = [...document.querySelectorAll('*')].find(e =>
                            getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
                        if (!el) return;
                        const heading = [...el.querySelectorAll('h2, h3, p, div, span')].find(
                            n => /What changed|ما الذي تغيّر|ما الذي تغير/i.test(n.textContent || '') && n.children.length === 0
                        );
                        if (heading) {
                            const box = heading.getBoundingClientRect();
                            const host = el.getBoundingClientRect();
                            el.scrollTop += (box.top - host.top) - 150;
                        } else {
                            el.scrollTop = 1180;
                        }
                    }"""
                )
                page.wait_for_timeout(1500)
                path = OUT / f"branch-compare-report-{locale}.png"
                page.screenshot(path=str(path), full_page=False, type="png")
                print("saved", path)
            finally:
                ctx.close()
        b.close()


if __name__ == "__main__":
    main()
