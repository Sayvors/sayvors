"""E2E check: every dashboard page, tab, view and filter renders cleanly.

The dashboard information architecture (apps/web/lib/dashboard-ia.ts) has six
primary sections + Settings, each with tabs and view/filter deep links.
This check walks every one of them in one browser session and fails with the
full list of URLs that errored (console errors, HTTP >= 400 except 401,
redirect to /login, or a Next.js error boundary).
"""
from __future__ import annotations

import time
from pathlib import Path

from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _close_context,
    _dismiss_first_visit_tour,
    _log,
    _login_web,
    _new_context,
    _save_failure_screenshot,
)

# (label, path) mirroring apps/web/lib/dashboard-ia.ts and the view/filter
# query values each section page reads. Keep in sync with the UI.
DASHBOARD_SWEEP: tuple[tuple[str, str], ...] = (
    # Today
    ("today", "/dashboard"),
    ("today:needsDecision", "/dashboard?tab=needsDecision"),
    ("today:branchPulse", "/dashboard?tab=branchPulse"),
    # Customers
    ("customers:inbox:all", "/dashboard/customers?tab=inbox"),
    ("customers:inbox:reviews", "/dashboard/customers?tab=inbox&view=reviews"),
    ("customers:inbox:reviews:need_approval", "/dashboard/customers?tab=inbox&view=reviews&reviews_tab=need_approval"),
    ("customers:inbox:reviews:edited", "/dashboard/customers?tab=inbox&view=reviews&reviews_tab=edited"),
    ("customers:inbox:feedback", "/dashboard/customers?tab=inbox&view=customer-feedback"),
    ("customers:inbox:approvals", "/dashboard/customers?tab=inbox&view=approvals"),
    ("customers:inbox:approvals:approved", "/dashboard/customers?tab=inbox&view=approvals&approval_status=approved"),
    ("customers:inbox:approvals:rejected", "/dashboard/customers?tab=inbox&view=approvals&approval_status=rejected"),
    ("customers:inbox:tickets", "/dashboard/customers?tab=inbox&view=tickets"),
    ("customers:inbox:tickets:all", "/dashboard/customers?tab=inbox&view=tickets&status=all"),
    ("customers:inbox:tickets:resolved", "/dashboard/customers?tab=inbox&view=tickets&status=resolved"),
    ("customers:inbox:tickets:dismissed", "/dashboard/customers?tab=inbox&view=tickets&status=dismissed"),
    ("customers:inbox:outbox", "/dashboard/customers?tab=inbox&view=outbox"),
    ("customers:leads:contacts", "/dashboard/customers?tab=customersLeads"),
    ("customers:inbox:leads", "/dashboard/customers?tab=inbox&filter=leads"),
    ("customers:inbox:spam", "/dashboard/customers?tab=inbox&filter=spam"),
    # Branches
    ("branches:all", "/dashboard/branches?tab=allBranches"),
    ("branches:attention", "/dashboard/branches?tab=needsAttention"),
    # Protection
    ("protection:alerts", "/dashboard/protection?tab=alertsCases"),
    ("protection:changes", "/dashboard/protection?tab=branchChanges"),
    ("protection:scanning", "/dashboard/protection?tab=scanningMonitoring"),
    ("protection:info", "/dashboard/protection?tab=info"),
    # Growth
    ("growth:performance", "/dashboard/growth?tab=performance"),
    ("growth:reviewRequests", "/dashboard/growth?tab=reviewRequests"),
    ("growth:performance:growth", "/dashboard/growth?tab=performance&view=growth"),
    ("growth:performance:foodics", "/dashboard/growth?tab=performance&view=foodics"),
    ("growth:visibility", "/dashboard/growth?tab=visibility"),
    ("growth:visibility:compare", "/dashboard/growth?tab=visibility&view=compare"),
    ("growth:visibility:rank-grid", "/dashboard/growth?tab=visibility&view=rank-grid"),
    ("growth:content:posts", "/dashboard/growth?tab=content"),
    ("growth:content:google", "/dashboard/growth?tab=content&view=google"),
    ("growth:content:recommend", "/dashboard/growth?tab=content&view=recommend"),
    # Reports
    ("reports:monthly", "/dashboard/reports?tab=monthlyReport"),
    ("reports:monthly:review-topics", "/dashboard/reports?tab=monthlyReport&section=review-topics"),
    ("reports:monthly:employee-mentions", "/dashboard/reports?tab=monthlyReport&section=employee-mentions"),
    ("reports:custom", "/dashboard/reports?tab=customReportsExport"),
    ("reports:history", "/dashboard/reports?tab=historyScheduling"),
    # Settings
    ("settings:account", "/dashboard/settings?tab=accountTeam"),
    ("settings:account:profile", "/dashboard/settings?tab=accountTeam&view=profile"),
    ("settings:account:members", "/dashboard/settings?tab=accountTeam&view=members"),
    ("settings:connections", "/dashboard/settings?tab=connections"),
    ("settings:connections:verification", "/dashboard/settings?tab=connections&view=verification"),
    ("settings:ai", "/dashboard/settings?tab=aiAutomations"),
    ("settings:ai:lead-automation", "/dashboard/settings?tab=aiAutomations&view=lead-automation"),
    ("settings:ai:memory", "/dashboard/settings?tab=aiAutomations&view=memory"),
    ("settings:ai:databank", "/dashboard/settings?tab=aiAutomations&view=databank"),
    ("settings:ai:business-intake", "/dashboard/settings?tab=aiAutomations&view=business-intake"),
    ("settings:ai:playground", "/dashboard/settings?tab=aiAutomations&view=playground"),
    ("settings:billing", "/dashboard/settings?tab=planBilling"),
    ("settings:billing:usage", "/dashboard/settings?tab=planBilling&view=usage"),
    ("settings:billing:plans", "/dashboard/settings?tab=planBilling&view=plans"),
    ("settings:billing:credit", "/dashboard/settings?tab=planBilling&view=credit"),
    ("settings:billing:topup", "/dashboard/settings?tab=planBilling&view=topup"),
)


def _check_dashboard_sweep(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Walk every dashboard page/tab/view/filter and report every failure."""
    web = web_url.rstrip("/")
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    errors: list[str] = []
    bad_responses: list[str] = []
    failures: list[str] = []
    checked = 0

    def _new_page():
        """Fresh page + collectors; state (cookies) lives on the context."""
        p = context.new_page()
        _attach_error_collectors(
            p, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED
        )
        p.on(
            "response",
            lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
            if r.status >= 400 and r.status != 401
            else None,
        )
        return p

    page = _new_page()
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        for label, path in DASHBOARD_SWEEP:
            errors.clear()
            bad_responses.clear()
            try:
                page.goto(f"{web}{path}", wait_until="domcontentloaded", timeout=60000)
            except Exception as exc:  # noqa: BLE001 - collect and continue
                msg = f"{label} ({path}): navigation error: {str(exc).splitlines()[0]}"
                failures.append(msg)
                _log(f"sweep FAIL: {msg}")
                # A failed navigation (e.g. a redirect loop) can leave a
                # client navigation in flight that would interrupt the next
                # goto. Use a fresh page instead of retrying on this one.
                try:
                    page.close()
                except Exception:  # noqa: BLE001
                    pass
                page = _new_page()
                continue
            try:
                page.locator("#dashboard-sidebar").wait_for(
                    state="visible", timeout=30000
                )
            except Exception:  # noqa: BLE001
                msg = f"{label} ({path}): sidebar did not render (url={page.url})"
                failures.append(msg)
                _log(f"sweep FAIL: {msg}")
                continue
            if "/login" in page.url or "/onboarding" in page.url:
                msg = f"{label} ({path}): redirected unexpectedly to {page.url}"
                failures.append(msg)
                _log(f"sweep FAIL: {msg}")
                continue
            # Let the page's client fetches settle (bounded; stacks poll slowly).
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:  # noqa: BLE001 - slow page, still check what loaded
                pass
            # A short settle so a late console error (e.g. a React render
            # warning from a fetch-triggered re-render) is still attributed
            # to this URL rather than the next one.
            page.wait_for_timeout(1200)
            body_text = page.locator("body").inner_text()
            if "Application error" in body_text or "Unhandled Runtime Error" in body_text:
                msg = f"{label} ({path}): rendered a Next.js error boundary"
                failures.append(msg)
                _log(f"sweep FAIL: {msg}")
                continue
            if bad_responses:
                msg = f"{label} ({path}): HTTP errors {bad_responses[:3]}"
                failures.append(msg)
                _log(f"sweep FAIL: {msg}")
            if errors:
                msg = f"{label} ({path}): browser errors {errors[:3]}"
                failures.append(msg)
                _log(f"sweep FAIL: {msg}")
            if not bad_responses and not errors:
                checked += 1
                _log(f"sweep ok: {label} ({path})")
            # Give any client-side navigation from this page time to settle so
            # it cannot interrupt the next goto.
            page.wait_for_timeout(300)

        # Inbox filter chips (client-side filters, not URL params).
        inbox_path = "/dashboard/customers?tab=inbox"
        errors.clear()
        bad_responses.clear()
        try:
            page.goto(f"{web}{inbox_path}", wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:  # noqa: BLE001
            failures.append(
                f"inbox filters: navigation error: {str(exc).splitlines()[0]}"
            )
            raise AssertionError(
                f"Dashboard sweep failures ({len(failures)}):\n" + "\n".join(failures[:30])
            )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        filter_group = page.locator("button[aria-pressed]")
        chip_count = filter_group.count()
        clicked = 0
        for index in range(min(chip_count, 12)):
            chip = filter_group.nth(index)
            try:
                if not chip.is_visible() or chip.is_disabled():
                    continue
                chip.click(timeout=5000)
                clicked += 1
                page.wait_for_timeout(150)
            except Exception as exc:  # noqa: BLE001
                failures.append(
                    f"inbox filter chip #{index}: could not click: {str(exc).splitlines()[0]}"
                )
        if errors:
            failures.append(
                f"inbox filter chips ({clicked} clicked): browser errors {errors[:5]}"
            )
        if bad_responses:
            failures.append(
                f"inbox filter chips ({clicked} clicked): HTTP errors {bad_responses[:5]}"
            )

        if failures:
            raise AssertionError(
                f"Dashboard sweep failures ({len(failures)} of {len(DASHBOARD_SWEEP)} views):\n"
                + "\n".join(failures[:30])
            )
        _log(
            f"dashboard sweep: {checked} page/tab/view URLs and "
            f"{clicked} inbox filter chips rendered cleanly"
        )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "dashboard-sweep")
        raise
    finally:
        _close_context(context)
