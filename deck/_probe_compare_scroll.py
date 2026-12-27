from playwright.sync_api import sync_playwright
import asyncio, sys, json
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "services" / "api"))
WEB = "https://dev-web.sayvors.com"

def login(page):
    page.goto(WEB + "/login", wait_until="domcontentloaded", timeout=60000)
    page.locator("#email").wait_for(state="visible", timeout=60000)
    page.wait_for_function("""() => { const el = document.querySelector('#email'); return el && Object.keys(el).some(k => k.startsWith('__reactFiber$') || k.startsWith('__reactProps$')); }""", timeout=60000)
    page.locator("#email").fill("deck.demo@sayvors.com")
    page.locator("#password").fill("DeckDemo-Pass-2026!")
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/dashboard", timeout=180000)

from app.database import async_session
from app.modules.users.models import User
from app.modules.channels.models import Channel
from sqlalchemy import select

async def ids():
    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == "deck.demo@sayvors.com"))).scalar_one()
        rows = (await db.execute(select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews"))).scalars().all()
        return sorted([r.id for r in rows])

own = asyncio.run(ids())
url = f"{WEB}/dashboard/benchmark/compare?main=own:{own[0]}&vs=own:{own[1]}&vs=saved:ChIJdeckpeer000001"

with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    ctx = b.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=2, reduced_motion="reduce")
    ctx.add_init_script("localStorage.setItem('sayvors-theme','light');localStorage.setItem('sayvors.locale','en');")
    page = ctx.new_page()
    login(page)
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    page.wait_for_timeout(5000)
    info = page.evaluate("""() => {
        const heads = [...document.querySelectorAll('h1, h2, h3')].map(h => ({tag: h.tagName, text: (h.textContent||'').slice(0,90)})).slice(0, 40);
        return {heads};
    }""")
    print(json.dumps(info, indent=1, ensure_ascii=False))
    ctx.close(); b.close()
