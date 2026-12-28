"""Full-page deck capture for today's delivery.

Captures the 16 deck screens in English and Arabic plus the I1 Home file,
using the local web/API, the demo account only, light mode, 1440 CSS px wide
at 2x. English captures run against the English demo sample content; before
Arabic captures the Arabic sample-content seed is applied (and restored
afterwards).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "services" / "api"
DECK_DIR = REPO_ROOT / "deck"
sys.path.insert(0, str(API_DIR))

WEB_URL = os.environ.get("DECK_WEB_URL", "http://localhost:3010")
EMAIL = "deck.demo@sayvors.com"
PASSWORD = "DeckDemo-Pass-2026!"
OUT_DIR = DECK_DIR / "final_screens"
VIEWPORT = {"width": 1440, "height": 1000}
COMPETITOR_PLACE_ID = "ChIJdeckpeer000001"


def login(ctx, page):
    """Authenticate the demo account via the local API.

    The local API sets cookies for .sayvors.com (production default), which a
    localhost browser cannot store, so copy the issued tokens onto localhost
    for the capture context only.
    """
    import httpx

    res = httpx.post(
        f"{WEB_URL}/api/v1/auth/login",
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
    )
    res.raise_for_status()
    latest: dict[str, str] = {}
    for key, value in res.headers.multi_items():
        if key.lower() != "set-cookie":
            continue
        first = value.split(";")[0]
        if "=" not in first:
            continue
        name, token = first.split("=", 1)
        if token:
            latest[name] = token
    if "access_token" not in latest:
        raise RuntimeError("local API did not issue an access token")
    ctx.add_cookies([
        {
            "name": name,
            "value": token,
            "url": WEB_URL,
            "httpOnly": name not in ("csrf_token",),
        }
        for name, token in latest.items()
    ])
    page.goto(f"{WEB_URL}/dashboard", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_url("**/dashboard**", timeout=60000)
    page.wait_for_load_state("domcontentloaded")


def settle(page, ms: int = 2500):
    try:
        page.wait_for_load_state("networkidle", timeout=25000)
    except Exception:
        pass
    page.wait_for_timeout(ms)


def goto(page, path: str):
    page.goto(f"{WEB_URL}{path}", wait_until="domcontentloaded", timeout=60000)


def wait_body(page, pattern: str, timeout: int = 35000):
    try:
        page.wait_for_function(
            """(src) => new RegExp(src, 'i').test(document.body.innerText || '')""",
            arg=pattern,
            timeout=timeout,
        )
    except Exception:
        pass


def expand_business_details(page):
    page.evaluate(
        """() => {
            const b = [...document.querySelectorAll('button')].find(
                x => /Business Details|تفاصيل النشاط|بيانات النشاط/i.test(x.innerText || '')
            );
            if (b && b.getAttribute('aria-expanded') !== 'true') b.click();
        }"""
    )
    page.wait_for_timeout(1800)


def full_height(page) -> int:
    h = page.evaluate(
        """() => {
            let best = Math.max(document.documentElement.scrollHeight || 0, document.body.scrollHeight || 0);
            for (const el of document.querySelectorAll('*')) {
                const cs = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') && r.width >= 600 && el.scrollHeight > el.clientHeight + 40) {
                    best = Math.max(best, el.scrollHeight);
                }
            }
            return Math.min(Math.max(Math.round(best), 1000), 8000);
        }"""
    )
    return int(h)


def shot(page, name: str, locale: str):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    h = full_height(page)
    page.set_viewport_size({"width": VIEWPORT["width"], "height": h})
    page.wait_for_timeout(900)
    h2 = full_height(page)
    if h2 != h:
        page.set_viewport_size({"width": VIEWPORT["width"], "height": h2})
        page.wait_for_timeout(500)
    path = OUT_DIR / f"{name}-{locale}.png"
    page.mouse.move(700, 40)
    page.wait_for_timeout(200)
    page.screenshot(path=str(path), full_page=False, type="png")
    page.set_viewport_size(VIEWPORT)
    page.wait_for_timeout(400)
    print(f"  [saved] {path.name} ({page.viewport_size['width']}x{h2})")


def get_channels():
    async def _q():
        from app.database import async_session
        from app.modules.channels.models import Channel
        from app.modules.users.models import User
        from sqlalchemy import select

        async with async_session() as db:
            u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
            rows = (await db.execute(
                select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
            )).scalars().all()
            return [{"id": r.id, "name": r.display_name or ""} for r in rows]

    return asyncio.run(_q())


def run_seed(args: list[str]):
    subprocess.run(
        [sys.executable, str(DECK_DIR / "seed_arabic_demo.py"), *args],
        cwd=str(API_DIR),
        check=True,
    )


def capture_locale(browser, locale: str, channels, only: set[str]):
    ctx = browser.new_context(
        viewport=VIEWPORT,
        device_scale_factor=2,
        reduced_motion="reduce",
    )
    ctx.add_init_script(
        "localStorage.setItem('sayvors-theme','light');"
        f"localStorage.setItem('sayvors.locale','{locale}');"
        "localStorage.setItem('sayvors.tour','skipped');"
        "try { const _g = Storage.prototype.getItem; Storage.prototype.getItem = function(k) {"
        " if (String(k).startsWith('sayvors.pageGuide.')) return '1'; return _g.apply(this, arguments); }; } catch (e) {}"
    )
    page = ctx.new_page()
    print(f"\n=== locale: {locale} ===")
    try:
        for attempt in range(3):
            try:
                login(ctx, page)
                break
            except Exception as exc:
                print(f"  login attempt {attempt + 1} failed: {exc}")
                time.sleep(3)

        channels_sorted = sorted(channels, key=lambda c: c["name"])
        own_ids = [c["id"] for c in channels_sorted]
        guard_channel_id = own_ids[0] if own_ids else ""

        def want(name: str) -> bool:
            return not only or name in only

        if want("dashboard-home") or want("home-dashboard"):
            print("[capture] dashboard-home")
            goto(page, "/dashboard")
            settle(page, 3500)
            wait_body(page, r"3 branches|3 فروع|66|4\.3")
            settle(page, 1500)
            if want("dashboard-home"):
                shot(page, "dashboard-home", locale)
            if want("home-dashboard"):
                shot(page, "home-dashboard", locale)

        if want("review-with-drafted-reply"):
            print("[capture] review-with-drafted-reply")
            goto(page, "/dashboard/reviews?tab=need_approval")
            try:
                page.wait_for_selector("article textarea", timeout=25000)
            except Exception:
                pass
            settle(page, 2500)
            shot(page, "review-with-drafted-reply", locale)

        if want("approval-mode-settings"):
            print("[capture] approval-mode-settings")
            goto(page, "/dashboard/channels")
            settle(page, 3500)
            try:
                btn = page.get_by_role("button", name=__import__("re").compile(r"AI settings|إعدادات الذكاء", __import__("re").I))
                if btn.count() > 0:
                    btn.first.click(timeout=4000)
                    page.wait_for_timeout(2500)
            except Exception:
                pass
            settle(page, 1200)
            shot(page, "approval-mode-settings", locale)

        if want("guard-monitoring"):
            print("[capture] guard-monitoring")
            goto(page, "/dashboard/guard")
            settle(page, 4000)
            wait_body(page, r"Guard mode|وضع الحارس")
            settle(page, 1500)
            shot(page, "guard-monitoring", locale)

        if want("guard-brand-protection"):
            print("[capture] guard-brand-protection")
            goto(page, "/dashboard/guard?tab=brand")
            settle(page, 4000)
            wait_body(page, r"Official branches|الفروع الرسمية|OPEN FAKE")
            settle(page, 1500)
            shot(page, "guard-brand-protection", locale)

        if want("guard-brand-protection-detail"):
            print("[capture] guard-brand-protection-detail")
            if "tab=brand" not in page.url:
                goto(page, "/dashboard/guard?tab=brand")
                settle(page, 4000)
            shot(page, "guard-brand-protection-detail", locale)

        if want("guard-change-detail"):
            print("[capture] guard-change-detail")
            goto(page, f"/dashboard/guard/locations/{guard_channel_id}")
            settle(page, 4000)
            shot(page, "guard-change-detail", locale)

        if want("dashboard-analytics-top"):
            print("[capture] dashboard-analytics-top")
            goto(page, "/dashboard/analytics")
            settle(page, 5000)
            shot(page, "dashboard-analytics-top", locale)

        if want("dashboard-branches"):
            print("[capture] dashboard-branches")
            if "/dashboard/analytics" not in page.url:
                goto(page, "/dashboard/analytics")
                settle(page, 4500)
            wait_body(page, r"Location league|ترتيب المواقع|دوري المواقع")
            settle(page, 1200)
            shot(page, "dashboard-branches", locale)

        if want("branch-compare-report"):
            print("[capture] branch-compare-report")
            url = "/dashboard/benchmark/compare"
            if len(own_ids) >= 2:
                url += f"?main=own:{own_ids[0]}&vs=own:{own_ids[1]}&vs=saved:{COMPETITOR_PLACE_ID}"
            goto(page, url)
            settle(page, 4500)
            wait_body(page, r"What changed|ما الذي تغيّر")
            settle(page, 1200)
            shot(page, "branch-compare-report", locale)

        if want("critical-review-alert"):
            print("[capture] critical-review-alert")
            goto(page, "/dashboard")
            settle(page, 3500)
            try:
                page.evaluate(
                    """() => {
                        const btn = document.querySelector('button[aria-controls="attention-drafts-body"]');
                        if (btn && btn.getAttribute('aria-expanded') !== 'true') btn.click();
                    }"""
                )
                page.wait_for_timeout(2500)
            except Exception:
                pass
            shot(page, "critical-review-alert", locale)

        if want("whatsapp-inbox"):
            print("[capture] whatsapp-inbox")
            goto(page, "/dashboard/channels/inbox")
            settle(page, 3500)
            shot(page, "whatsapp-inbox", locale)

        if want("whatsapp-connection"):
            print("[capture] whatsapp-connection")
            goto(page, "/dashboard/channels/whatsapp?tab=numbers")
            settle(page, 3500)
            shot(page, "whatsapp-connection", locale)

        if want("ai-assistant-approval"):
            print("[capture] ai-assistant-approval")
            goto(page, "/dashboard/approvals")
            settle(page, 3500)
            shot(page, "ai-assistant-approval", locale)

        if want("tickets"):
            print("[capture] tickets")
            goto(page, "/dashboard/tickets")
            settle(page, 3500)
            wait_body(page, r"Wrong order|طلب خاطئ|Dirty table|طاولة متسخة|No tickets|لا توجد تذاكر")
            settle(page, 1200)
            shot(page, "tickets", locale)

        if want("locations-bulk-edit"):
            print("[capture] locations-bulk-edit")
            goto(page, "/dashboard/locations")
            settle(page, 4500)
            try:
                page.locator("select").first.select_option("__all__")
                page.wait_for_timeout(2200)
                expand_business_details(page)
            except Exception as exc:
                print("    bulk-edit toggle failed:", exc)
            settle(page, 1500)
            shot(page, "locations-bulk-edit", locale)
    finally:
        ctx.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    parser.add_argument("--locales", default="en,ar")
    args = parser.parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    locales = [s.strip() for s in args.locales.split(",") if s.strip()]

    from playwright.sync_api import sync_playwright

    channels = get_channels()
    print("channels:", [(c["name"], c["id"][:8]) for c in channels])
    backup = Path(r"C:\Users\it\AppData\Local\Temp\opencode\ar_demo_backup.json")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            if "en" in locales:
                capture_locale(browser, "en", channels, only)
            if "ar" in locales:
                try:
                    run_seed(["--backup", str(backup)])
                    capture_locale(browser, "ar", channels, only)
                finally:
                    if backup.exists():
                        run_seed(["--restore", str(backup)])
        finally:
            browser.close()
    print("\nDone.")


if __name__ == "__main__":
    main()
