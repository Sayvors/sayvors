"""Capture deck screenshots from the local Sayvors app.

Logs in as the sample demo user (see seed_deck_demo.py) and captures each
requested screen as a full-width PNG — light mode, no browser frame, EN + AR.

Run from the repo root (venv active):
    python deck/capture_screens.py
    python deck/capture_screens.py --only dashboard,reviews
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "services" / "api"
sys.path.insert(0, str(API_DIR))

WEB_URL = os.environ.get("DECK_WEB_URL", "https://dev-web.sayvors.com")
EMAIL = "deck.demo@sayvors.com"
PASSWORD = "DeckDemo-Pass-2026!"
OUT_DIR = Path(__file__).resolve().parent / "screenshots"

# Desktop width, light mode. Full-height viewport so the whole screen is visible.
VIEWPORT = {"width": 1440, "height": 1000}


def _login(page, web_url, email, password, expected_url="/dashboard"):
    page.goto(f"{web_url}/login", wait_until="domcontentloaded", timeout=60000)
    page.locator("#email").wait_for(state="visible", timeout=60000)
    page.wait_for_function(
        """() => {
            const el = document.querySelector('#email')
                || document.querySelector('form input')
                || document.querySelector('button')
                || document.querySelector('input');
            if (!el) return false;
            return Object.keys(el).some(
                (k) => k.startsWith('__reactFiber$') || k.startsWith('__reactProps$')
            );
        }""",
        timeout=60000,
    )
    page.locator("#email").fill(email)
    page.locator("#password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(re.compile(expected_url), timeout=120000)
    page.wait_for_load_state("domcontentloaded")


def _dismiss_tour(page):
    try:
        tour = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
            "button", name="Skip & exit"
        )
        tour.wait_for(state="visible", timeout=3000)
        tour.click()
    except Exception:
        pass


def _init_script(locale: str):
    return (
        "window.localStorage.setItem('sayvors-theme','light');"
        f"window.localStorage.setItem('sayvors.locale','{locale}');"
    )


def _settle(page, timeout=30000):
    """Let client-side fetch/query effects finish rendering."""
    try:
        page.wait_for_load_state("networkidle", timeout=timeout)
    except Exception:
        pass
    # a little extra for chart animations / suspense hydration
    page.wait_for_timeout(2500)


def _shot(page, name, locale):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{name}-{locale}.png"
    page.screenshot(path=str(path), full_page=False, type="png")
    print(f"  [saved] {path}")
    return path


def _goto(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(800)


def _dismiss_overlays(page):
    # Close any one-time promo banner/modal that covers content.
    for label in ("Not now", "Close", "Got it", "Dismiss"):
        try:
            btn = page.get_by_role("button", name=re.compile(label, re.I))
            if btn.count() > 0:
                btn.first.click(timeout=1000)
                page.wait_for_timeout(300)
                break
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="Comma-separated shot names to run")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    only = {s.strip() for s in args.only.split(",") if s.strip()}

    def want(name):
        return not only or name in only

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Output dir: {OUT_DIR}")
    print(f"Web: {WEB_URL}  user: {EMAIL}")

    # Resolve the demo user's Google channel ids (for the internal branch compare).
    channel_ids = []
    try:
        import asyncio as _aio
        from app.database import async_session
        from app.modules.channels.models import Channel
        from app.modules.users.models import User
        from sqlalchemy import select

        async def _ids():
            async with async_session() as db:
                u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
                rows = (await db.execute(
                    select(Channel).where(Channel.user_id == u.id, Channel.platform == "google_reviews")
                )).scalars().all()
                return [r.id for r in rows]
        channel_ids = _aio.run(_ids())
    except Exception as exc:  # noqa: BLE001
        print(f"  (could not resolve channel ids for compare: {exc})")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for locale in ("en", "ar"):
            context = browser.new_context(viewport=VIEWPORT, device_scale_factor=2)
            context.add_init_script(_init_script(locale))
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
            print(f"\n=== Locale: {locale} ===")
            try:
                _login(page, WEB_URL, EMAIL, PASSWORD)
                _dismiss_tour(page)
                _dismiss_overlays(page)

                def _wait_dashboard(extra=4000):
                    # The glance cards hydrate after 8 per-branch fetches, so a
                    # plain networkidle can land on the "0 branches" placeholder.
                    try:
                        page.wait_for_load_state("networkidle", timeout=25000)
                    except Exception:
                        pass
                    page.wait_for_timeout(extra)

                if want("dashboard"):
                    print("[capture] 01 dashboard (all branches)")
                    _goto(page, f"{WEB_URL}/dashboard")
                    _wait_dashboard(5000)
                    _shot(page, "01-dashboard-branches", locale)

                if want("alert"):
                    print("[capture] 04 critical review alert (dashboard needs-attention)")
                    _goto(page, f"{WEB_URL}/dashboard")
                    _wait_dashboard(5000)
                    # Expand the drafted-replies accordion so the 1-star review
                    # and its AI draft show inside the "Needs attention" alert.
                    try:
                        drafts_btn = page.get_by_role(
                            "button", name=re.compile(r"drafted replies|ردود|مسودات", re.I)
                        )
                        if drafts_btn.count() > 0:
                            drafts_btn.first.click(timeout=3000)
                            page.wait_for_timeout(1500)
                        panel = page.get_by_label("Needs attention")
                        if panel.count() > 0:
                            panel.first.scroll_into_view_if_needed()
                            page.wait_for_timeout(600)
                    except Exception:
                        pass
                    _shot(page, "04-critical-review-alert", locale)

                if want("reviews"):
                    print("[capture] 02 review + AI-drafted reply (Need Approval)")
                    _goto(page, f"{WEB_URL}/dashboard/reviews?tab=need_approval")
                    # Wait for a draft card (AI DRAFT badge / textarea).
                    try:
                        page.wait_for_selector("article textarea", timeout=20000)
                    except Exception:
                        pass
                    _settle(page)
                    _shot(page, "02-review-with-reply", locale)

                if want("compare"):
                    print("[capture] 03 branch compare report")
                    url = f"{WEB_URL}/dashboard/benchmark/compare"
                    if len(channel_ids) >= 2:
                        qs = f"?main=own:{channel_ids[0]}"
                        for cid in channel_ids[1:3]:
                            qs += f"&vs=own:{cid}"
                        url = f"{WEB_URL}/dashboard/benchmark/compare{qs}"
                    _goto(page, url)
                    _dismiss_overlays(page)
                    _settle(page, timeout=40000)
                    # Scroll the inner scroll container to the metrics
                    # comparison (lifetime standing + period table).
                    try:
                        page.evaluate(
                            """() => {
                                const el = document.querySelector('.team-ui.overflow-y-auto') 
                                    || [...document.querySelectorAll('*')].find(e =>
                                        getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
                                if (el) el.scrollTop = 1180;
                            }"""
                        )
                        page.wait_for_timeout(1200)
                    except Exception:
                        pass
                    _shot(page, "03-branch-compare", locale)

                if want("approvals"):
                    print("[capture] 05 approval mode settings (channel AI settings)")
                    _goto(page, f"{WEB_URL}/dashboard/channels")
                    _settle(page)
                    # Expand the first "AI settings" card.
                    try:
                        btn = page.get_by_role("button", name=re.compile(r"AI settings|إعدادات", re.I))
                        if btn.count() > 0:
                            btn.first.click(timeout=3000)
                            page.wait_for_timeout(1500)
                    except Exception:
                        pass
                    _settle(page)
                    _shot(page, "05-approval-mode", locale)

                if want("guard"):
                    print("[capture] 06 guard / brand protection")
                    _goto(page, f"{WEB_URL}/dashboard/guard?tab=brand")
                    _settle(page, timeout=40000)
                    # Scroll directly to the suspicious-listings alert cards
                    # (fake listing + lookalike domain) by their badge text.
                    try:
                        card = page.get_by_text(
                            re.compile(r"Lookalike domain|نطاق مشابه|Suspected fake listing", re.I)
                        )
                        if card.count() > 0:
                            card.last.scroll_into_view_if_needed(timeout=5000)
                            page.evaluate(
                                """() => {
                                    const el = [...document.querySelectorAll('*')].find(e =>
                                        getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
                                    if (el) el.scrollTop -= 150;
                                }"""
                            )
                            page.wait_for_timeout(1200)
                    except Exception:
                        pass
                    _shot(page, "06-guard-brand-protection", locale)

                if want("analytics"):
                    print("[capture] 01b analytics (branch league: rating, reviews, response rate)")
                    _goto(page, f"{WEB_URL}/dashboard/analytics")
                    _settle(page, timeout=40000)
                    try:
                        page.evaluate(
                            """() => {
                                const el = document.querySelector('.team-ui.overflow-y-auto')
                                    || [...document.querySelectorAll('*')].find(e =>
                                        getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
                                if (el) el.scrollTop = 620;
                            }"""
                        )
                        page.wait_for_timeout(1200)
                    except Exception:
                        pass
                    _shot(page, "01b-analytics-branches", locale)

                if want("whatsapp"):
                    print("[capture] 07 whatsapp")
                    _goto(page, f"{WEB_URL}/dashboard/channels/inbox")
                    _settle(page)
                    _shot(page, "07-whatsapp", locale)

                if errors:
                    print("  Browser errors (non-fatal):")
                    for e in errors[:10]:
                        print(f"    - {e}")
            finally:
                context.close()
        browser.close()

    print("\nDone.")


if __name__ == "__main__":
    sys.exit(main())