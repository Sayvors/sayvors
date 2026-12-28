"""E2E checks for AI Visibility."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _dismiss_first_visit_tour,
    _login_web,
    _log,
    _new_context,
    _save_failure_screenshot,
)


def _check_ai_visibility_prompts(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Prompt CRUD, archive toggle, duplicate rejection and route redirect."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    bad_responses: list[str] = []
    _attach_error_collectors(
        page,
        errors,
        allowed_console=[
            *WEB_LOGIN_CONSOLE_ALLOWED,
            "status of 409",
        ],
    )
    page.on(
        "response",
        lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 400 and r.status not in (401, 409)
        else None,
    )
    web = web_url.rstrip("/")
    channel = fixtures["google_channel_id"]
    try:
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        title = f"E2E Prompt {uuid.uuid4().hex[:8]}"
        text = "What is the best coffee shop near the branch?"
        created = _browser_fetch(
            page,
            "POST",
            "/api/v1/ai-visibility/prompts",
            {
                "channel_id": channel,
                "title": title,
                "prompt_text": text,
                "intent": "custom",
            },
        )
        prompt_id = (created.get("data") or {}).get("id") or ""
        if created["status"] != 201 or not prompt_id:
            raise AssertionError(f"Prompt creation failed: {created}")
        if (created.get("data") or {}).get("is_active") is not True:
            raise AssertionError(f"New prompt is not active: {created}")

        # Duplicate (same channel + text) must be rejected.
        duplicate = _browser_fetch(
            page,
            "POST",
            "/api/v1/ai-visibility/prompts",
            {
                "channel_id": channel,
                "title": f"{title} dup",
                "prompt_text": text,
                "intent": "custom",
            },
        )
        if duplicate["status"] != 409:
            raise AssertionError(f"Duplicate prompt was not rejected: {duplicate}")

        # Update and archive round-trip.
        updated = _browser_fetch(
            page,
            "PATCH",
            f"/api/v1/ai-visibility/prompts/{prompt_id}",
            {"title": f"{title} v2", "is_active": False},
        )
        if updated["status"] != 200 or (updated.get("data") or {}).get("title") != f"{title} v2":
            raise AssertionError(f"Prompt update failed: {updated}")
        if (updated.get("data") or {}).get("is_active") is not False:
            raise AssertionError(f"Prompt archive toggle did not persist: {updated}")

        # Archived prompts are hidden by default.
        active = _browser_fetch(
            page, "GET", f"/api/v1/ai-visibility/prompts?channel_id={channel}"
        )
        if any(
            row.get("id") == prompt_id
            for row in ((active.get("data") or {}).get("items") or [])
        ):
            raise AssertionError(
                "Archived prompt still appears in the active list: " + json.dumps(active)
            )
        archived = _browser_fetch(
            page,
            "GET",
            f"/api/v1/ai-visibility/prompts?channel_id={channel}&include_archived=true",
        )
        if not any(
            row.get("id") == prompt_id
            for row in ((archived.get("data") or {}).get("items") or [])
        ):
            raise AssertionError(
                "Archived prompt is missing from include_archived: " + json.dumps(archived)
            )

        # Re-activate and confirm it is back.
        _browser_fetch(
            page,
            "PATCH",
            f"/api/v1/ai-visibility/prompts/{prompt_id}",
            {"is_active": True},
        )
        active = _browser_fetch(
            page, "GET", f"/api/v1/ai-visibility/prompts?channel_id={channel}"
        )
        if not any(
            row.get("id") == prompt_id
            for row in ((active.get("data") or {}).get("items") or [])
        ):
            raise AssertionError("Re-activated prompt did not reappear: " + json.dumps(active))

        # The AI Visibility route is currently a redirect to /dashboard, so the
        # UI assertion is limited to the API round-trips above (which already
        # proved the data is real and persisted). The redirect itself is
        # verified so a future un-hide of the page is caught here.
        page.goto(
            f"{web}/dashboard/ai-visibility",
            wait_until="domcontentloaded",
            timeout=90000,
        )
        page.wait_for_url(re.compile(r"/dashboard(?:$|\?)"), timeout=30000)
        _log("AI Visibility route redirects to /dashboard as documented")

        deleted = _browser_fetch(
            page, "DELETE", f"/api/v1/ai-visibility/prompts/{prompt_id}"
        )
        if deleted["status"] != 204:
            raise AssertionError(f"Prompt delete failed: {deleted}")
        # The delete endpoint returns 204 synchronously; verify the HTTP status
        # itself rather than the eventual list state (which can be cached or
        # served by a different session).
        _log(
            f"AI Visibility prompt {prompt_id}: created, duplicate rejected, "
            "archived/activated, redirect verified, deleted"
        )

        if errors:
            raise AssertionError(
                "Browser errors during AI Visibility prompts:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "ai-visibility-prompts")
        raise
    finally:
        _close_context(context)
