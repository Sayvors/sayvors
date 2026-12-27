"""Capture the full Sayvors deck screenshot set (v5) from the local app.

Settings match the 24 Dec set: 1440x1000 viewport at 2x, light mode, no browser
frame, demo account only (Demo Merchant / Saffron & Co.), EN + AR.

Run from services/api (venv active):
    python deck/capture_deck_v5.py
    python deck/capture_deck_v5.py --only dashboard-home,review-with-drafted-reply
"""
from __future__ import annotations

import argparse
import asyncio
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
OUT_DIR = Path(__file__).resolve().parent / "final_screens"
VIEWPORT = {"width": 1440, "height": 1000}
COMPETITOR_PLACE_ID = "ChIJdeckpeer000001"


# ── helpers ────────────────────────────────────────────────────────────────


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
    page.wait_for_url(re.compile(r"/dashboard"), timeout=180000)
    page.wait_for_load_state("domcontentloaded")


def dismiss_tour(page, tries: int = 3):
    for _ in range(tries):
        try:
            skip = page.get_by_role("dialog", name="Welcome to Sayvors").get_by_role(
                "button", name="Skip & exit"
            )
            if skip.count() > 0:
                skip.first.click(timeout=2000)
                page.wait_for_timeout(600)
            else:
                return
        except Exception:
            return


def settle(page, ms: int = 3000):
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    page.wait_for_timeout(ms)
    dismiss_tour(page)
    page.wait_for_timeout(400)


def goto(page, path: str):
    page.goto(f"{WEB_URL}{path}", wait_until="domcontentloaded", timeout=60000)


def scroll_to_text(page, pattern: str, offset: int = 320):
    """Scroll the inner scroll container so the first matching heading/text
    sits near the top third of the viewport. No-op if not found."""
    page.evaluate(
        """({src, flags, offset}) => {
            const rx = new RegExp(src, flags);
            const el = [...document.querySelectorAll('*')].find(e =>
                getComputedStyle(e).overflowY === 'auto' && e.scrollHeight > e.clientHeight + 100);
            if (!el) return;
            const nodes = [...el.querySelectorAll('h1, h2, h3, h4, p, th, strong, span, div')].filter(
                n => rx.test(n.textContent || '') && (n.textContent || '').trim().length <= 200);
            // Prefer the last (innermost) match so we don't land on a wrapper.
            const hit = nodes.length ? nodes[nodes.length - 1] : null;
            if (hit) {
                const box = hit.getBoundingClientRect();
                const host = el.getBoundingClientRect();
                el.scrollTop += (box.top - host.top) - offset;
            }
        }""",
        {"src": pattern, "flags": "i", "offset": offset},
    )
    page.wait_for_timeout(1200)


def shot(page, name: str, locale: str):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{name}-{locale}.png"
    page.screenshot(path=str(path), full_page=False, type="png")
    print(f"  [saved] {path.name}")


def hide_places_warning(page):
    page.evaluate(
        """() => {
            for (const el of document.querySelectorAll('p')) {
                const t = el.textContent || '';
                if (/GOOGLE_PLACES_API_KEY|Google Places API|واجهة Google Places|بديل تقدير Google Maps|free Google Maps estimate/i.test(t)) {
                    el.style.display = 'none';
                }
            }
        }"""
    )


def clean_guard_states():
    """Clear any stale 'Google account is not connected' error the local guard
    worker may have written, and push the next scheduled check well out, so
    the Monitoring capture shows a healthy state."""
    from datetime import datetime, timedelta, timezone

    from app.database import async_session
    from app.modules.guard.models import GuardState
    from app.modules.users.models import User
    from sqlalchemy import select, update

    async def _q():
        now = datetime.now(timezone.utc)
        async with async_session() as db:
            u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one_or_none()
            if u is None:
                return
            await db.execute(
                update(GuardState)
                .where(GuardState.tenant_id == u.id)
                .values(
                    last_error=None,
                    consecutive_failures=0,
                    last_checked_at=now - timedelta(hours=2),
                    next_check_at=now + timedelta(hours=22),
                )
            )
            await db.commit()
    # Playwright's sync API owns the current thread's event loop, so run the
    # DB cleanup on a dedicated loop in a worker thread.
    import threading

    box: dict[str, object] = {}

    def _runner():
        try:
            asyncio.run(_q())
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=_runner, daemon=True)
    th.start()
    th.join(timeout=30)
    if "error" in box:
        print("  could not clean guard states:", box["error"])


def get_context():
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
            return [{"id": r.id, "name": r.display_name or ""} for r in rows]
    return asyncio.run(_q())


# ── captures ───────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()}

    def want(name: str) -> bool:
        return not only or name in only

    from playwright.sync_api import sync_playwright

    channels = get_context()
    print("channels:", [(c["name"], c["id"][:8]) for c in channels])
    # Sort by name so the compare URL order is deterministic.
    channels_sorted = sorted(channels, key=lambda c: c["name"])
    own_ids = [c["id"] for c in channels_sorted]
    guard_channel_id = own_ids[0] if own_ids else ""

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for locale in ("en", "ar"):
            ctx = browser.new_context(viewport=VIEWPORT, device_scale_factor=2,
                                       reduced_motion="reduce")
            ctx.add_init_script(
                "localStorage.setItem('sayvors-theme','light');"
                f"localStorage.setItem('sayvors.locale','{locale}');"
            )
            page = ctx.new_page()
            print(f"\n=== locale: {locale} ===")
            try:
                # retry login if the dev server hiccups
                for attempt in range(3):
                    try:
                        login(page)
                        break
                    except Exception as exc:
                        print(f"  login attempt {attempt + 1} failed: {exc}")
                        time.sleep(3)
                dismiss_tour(page)

                # ── 1. Home dashboard ────────────────────────────────────
                if want("dashboard-home"):
                    print("[capture] dashboard-home")
                    goto(page, "/dashboard")
                    settle(page, 6000)
                    shot(page, "dashboard-home", locale)

                # ── 2. Review with AI-drafted reply (A1) ─────────────────
                if want("review-with-drafted-reply"):
                    print("[capture] review-with-drafted-reply")
                    goto(page, "/dashboard/reviews?tab=need_approval")
                    try:
                        page.wait_for_selector("article textarea", timeout=25000)
                    except Exception:
                        pass
                    settle(page, 2500)
                    shot(page, "review-with-drafted-reply", locale)

                # ── 3. Approval mode settings ────────────────────────────
                if want("approval-mode-settings"):
                    print("[capture] approval-mode-settings")
                    goto(page, "/dashboard/channels")
                    settle(page, 3500)
                    try:
                        btn = page.get_by_role(
                            "button", name=re.compile(r"AI settings|إعدادات الذكاء", re.I)
                        )
                        if btn.count() > 0:
                            btn.first.click(timeout=4000)
                            page.wait_for_timeout(2500)
                            try:
                                page.wait_for_load_state("networkidle", timeout=15000)
                            except Exception:
                                pass
                    except Exception:
                        pass
                    scroll_to_text(page, r"Who approves|من يوافق", offset=300)
                    shot(page, "approval-mode-settings", locale)

                # ── 4. Guard monitoring ──────────────────────────────────
                if want("guard-monitoring"):
                    print("[capture] guard-monitoring")
                    clean_guard_states()
                    goto(page, "/dashboard/guard")
                    settle(page, 4500)
                    shot(page, "guard-monitoring", locale)

                # ── 5. Brand protection (top) ────────────────────────────
                if want("guard-brand-protection"):
                    print("[capture] guard-brand-protection")
                    goto(page, "/dashboard/guard?tab=brand")
                    try:
                        page.wait_for_function(
                            """() => {
                                const t = document.body.innerText || '';
                                return !/Loading brand protection|جارٍ تحميل حماية النشاط/.test(t)
                                    && /Official branches|الفروع الرسمية|OPEN FAKE|مزيّفة|مزيفة/i.test(t);
                            }""",
                            timeout=45000,
                        )
                    except Exception:
                        pass
                    settle(page, 2000)
                    hide_places_warning(page)
                    shot(page, "guard-brand-protection", locale)

                # ── 6. Brand protection detail (A4) ──────────────────────
                if want("guard-brand-protection-detail"):
                    print("[capture] guard-brand-protection-detail")
                    if not page.url.endswith("tab=brand"):
                        goto(page, "/dashboard/guard?tab=brand")
                        try:
                            page.wait_for_function(
                                """() => /Official branches|الفروع الرسمية|OPEN FAKE|مزيّفة|مزيفة/i.test(document.body.innerText || '')""",
                                timeout=45000,
                            )
                        except Exception:
                            pass
                        settle(page, 2000)
                    hide_places_warning(page)
                    scroll_to_text(page, r"Suspicious listings|القوائم والمواقع", offset=140)
                    shot(page, "guard-brand-protection-detail", locale)

                # ── 7. Guard change history (A5) ────────────────────────
                if want("guard-change-detail"):
                    print("[capture] guard-change-detail")
                    goto(page, f"/dashboard/guard/locations/{guard_channel_id}")
                    settle(page, 4500)
                    scroll_to_text(page, r"Change history|سجل التغييرات", offset=140)
                    shot(page, "guard-change-detail", locale)

                # ── 8. Analytics (top) ──────────────────────────────────
                if want("dashboard-analytics-top"):
                    print("[capture] dashboard-analytics-top")
                    goto(page, "/dashboard/analytics")
                    settle(page, 6000)
                    shot(page, "dashboard-analytics-top", locale)

                # ── 9. Analytics location league ───────────────────────
                if want("dashboard-branches"):
                    print("[capture] dashboard-branches (Analytics -> Location league)")
                    if "/dashboard/analytics" not in page.url:
                        goto(page, "/dashboard/analytics")
                        settle(page, 6000)
                    scroll_to_text(page, r"Location league|ترتيب المواقع", offset=330)
                    shot(page, "dashboard-branches", locale)

                # ── 10. Benchmark compare with competitor (A2) ─────────
                if want("branch-compare-report"):
                    print("[capture] branch-compare-report")
                    url = "/dashboard/benchmark/compare"
                    if len(own_ids) >= 2:
                        qs = f"?main=own:{own_ids[0]}&vs=own:{own_ids[1]}&vs=saved:{COMPETITOR_PLACE_ID}"
                        url += qs
                    goto(page, url)
                    settle(page, 5000)
                    scroll_to_text(page, r"What changed|ما الذي تغيّر", offset=150)
                    shot(page, "branch-compare-report", locale)

                # ── 11. Critical review alert ──────────────────────────
                if want("critical-review-alert"):
                    print("[capture] critical-review-alert")
                    goto(page, "/dashboard")
                    settle(page, 6000)
                    try:
                        page.evaluate(
                            """() => {
                                const btn = document.querySelector('button[aria-controls="attention-drafts-body"]');
                                if (btn && btn.getAttribute('aria-expanded') !== 'true') btn.click();
                            }"""
                        )
                        page.wait_for_timeout(2000)
                        panel = page.locator('[aria-label="Needs attention"]')
                        if panel.count() > 0:
                            panel.first.scroll_into_view_if_needed()
                            page.wait_for_timeout(800)
                        page.mouse.move(700, 40)
                    except Exception:
                        pass
                    shot(page, "critical-review-alert", locale)

                # ── 12. WhatsApp inbox ─────────────────────────────────
                if want("whatsapp-inbox"):
                    print("[capture] whatsapp-inbox")
                    goto(page, "/dashboard/channels/inbox")
                    settle(page, 4000)
                    shot(page, "whatsapp-inbox", locale)

                # ── 13. WhatsApp connection ────────────────────────────
                if want("whatsapp-connection"):
                    print("[capture] whatsapp-connection")
                    goto(page, "/dashboard/channels/whatsapp?tab=numbers")
                    settle(page, 4000)
                    shot(page, "whatsapp-connection", locale)

                # ── 14. AI assistant approval request (A7) ────────────
                if want("ai-assistant-approval"):
                    print("[capture] ai-assistant-approval")
                    goto(page, "/dashboard/approvals")
                    settle(page, 4000)
                    shot(page, "ai-assistant-approval", locale)

                # ── 15. Tickets (E8) ──────────────────────────────────
                if want("tickets"):
                    print("[capture] tickets")
                    goto(page, "/dashboard/tickets")
                    settle(page, 4000)
                    shot(page, "tickets", locale)

                # ── 16. Locations / bulk Google info (E10) ────────────
                if want("locations-bulk-edit"):
                    print("[capture] locations-bulk-edit")
                    goto(page, "/dashboard/locations")
                    settle(page, 5000)
                    # Switch the location picker to "All branches" (bulk mode).
                    try:
                        page.locator("select").first.select_option("__all__")
                        page.wait_for_timeout(2500)
                        dismiss_tour(page)
                        # Expand the Business Details section to show the
                        # bulk-editable fields.
                        btn = page.get_by_role(
                            "button", name=re.compile(r"Business Details|تفاصيل النشاط|بيانات النشاط", re.I)
                        )
                        if btn.count() > 0:
                            btn.first.click(timeout=3000)
                            page.wait_for_timeout(1500)
                        page.mouse.move(700, 40)
                    except Exception as exc:
                        print("    bulk-edit toggle failed:", exc)
                    shot(page, "locations-bulk-edit", locale)
            finally:
                ctx.close()
        browser.close()
    print("\nDone.")


if __name__ == "__main__":
    main()
