"""E2E check: P2 historical backfill gating + on-demand classify/draft.

A tenant with a connect-import session must get:
- historical (pre-connection) reviews stored and shown in the Reviews inbox,
  but NO automatic ticket, bell alert or AI draft;
- recent reviews processed normally (classification/ticket + queued draft +
  notification);
- the new on-demand classify endpoint working for a historical review, and the
  existing on-demand draft endpoint able to reply to it later;
- the ConnectImportModal showing the updated P2 copy.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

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


async def _run_backfill(env: dict, user_id: str, channel_id: str) -> dict:
    """Seed an awaiting_scope import session and run two real reviews through
    the worker handler (one historical, one recent), then read the DB."""
    from sqlalchemy import func, select

    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels import reviews_worker
    from app.modules.channels.google_reviews import GoogleReview
    from app.modules.channels.models import (
        AutoReplyConfig,
        Channel,
        ChannelMessage,
        ConnectImportSession,
        ReviewIssue,
        ReviewReply,
    )
    from app.modules.notifications.models import Notification

    suffix = uuid.uuid4().hex[:8]
    old_id = f"accounts/e2e/locations/e2e/reviews/hist-{suffix}"
    new_id = f"accounts/e2e/locations/e2e/reviews/new-{suffix}"
    old_text = f"E2E historical review {suffix}: the 2022 visit was terrible"
    new_text = f"E2E recent review {suffix}: loved the coffee"
    session_id = str(uuid.uuid4())
    base_stats = {
        "reviews": 0,
        "new": 0,
        "replied": 0,
        "queued": 0,
        "skipped": 0,
        "adopted": 0,
        "errors": 0,
    }

    async with env["async_session"]() as db:
        db.add(
            ConnectImportSession(
                id=session_id,
                user_id=user_id,
                status="awaiting_scope",
                scope_days=180,
                draft_choice="new_only",
                total_locations=1,
                fetched_locations=1,
                total_reviews=2,
                fetched_reviews=2,
            )
        )
        config = (
            await db.execute(
                select(AutoReplyConfig).where(
                    AutoReplyConfig.channel_id == channel_id
                )
            )
        ).scalar_one_or_none()
        if config is None:
            db.add(
                AutoReplyConfig(
                    channel_id=channel_id,
                    enabled=True,
                    approval_mode="approval",
                    min_rating_auto=4,
                )
            )
        await db.commit()

        channel = await db.get(Channel, channel_id)
        config = (
            await db.execute(
                select(AutoReplyConfig).where(
                    AutoReplyConfig.channel_id == channel_id
                )
            )
        ).scalar_one()

        stats_old = dict(base_stats)
        await reviews_worker._handle_fetched_review(
            db,
            channel,
            config,
            None,
            GoogleReview(
                review_id=old_id,
                rating=1,
                text=old_text,
                reviewer_name="E2E Old Guest",
                updated_at=datetime(2022, 8, 1, tzinfo=timezone.utc),
            ),
            stats_old,
        )

        stats_new = dict(base_stats)
        await reviews_worker._handle_fetched_review(
            db,
            channel,
            config,
            None,
            GoogleReview(
                review_id=new_id,
                rating=5,
                text=new_text,
                reviewer_name="E2E New Guest",
                updated_at=datetime.now(timezone.utc),
            ),
            stats_new,
        )

    # The analytics consumer mirrors both into ReviewInsight (the table the
    # Reviews inbox reads): outbox -> Kafka -> consumer. Wait, bounded.
    deadline = time.time() + 30
    while time.time() < deadline:
        async with env["async_session"]() as db:
            rows = set(
                (
                    await db.execute(
                        select(ReviewInsight.review_id).where(
                            ReviewInsight.review_id.in_([old_id, new_id])
                        )
                    )
                ).scalars().all()
            )
        if {old_id, new_id} <= rows:
            break
        await asyncio.sleep(1)

    async with env["async_session"]() as db:
        async def count(model, *conds) -> int:
            return int(
                (
                    await db.execute(
                        select(func.count()).select_from(model).where(*conds)
                    )
                ).scalar_one()
            )

        notifications = (
            await db.execute(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.type == "review_pulled",
                )
            )
        ).scalars().all()
        new_reply_statuses = list(
            (
                await db.execute(
                    select(ReviewReply.status).where(ReviewReply.review_id == new_id)
                )
            ).scalars().all()
        )
        old_reply_statuses = list(
            (
                await db.execute(
                    select(ReviewReply.status).where(ReviewReply.review_id == old_id)
                )
            ).scalars().all()
        )
        return {
            "session_id": session_id,
            "old_id": old_id,
            "new_id": new_id,
            "old_text": old_text,
            "new_text": new_text,
            "stats_old": stats_old,
            "stats_new": stats_new,
            "old_messages": await count(
                ChannelMessage, ChannelMessage.platform_message_id == old_id
            ),
            "new_messages": await count(
                ChannelMessage, ChannelMessage.platform_message_id == new_id
            ),
            "old_insights": await count(
                ReviewInsight, ReviewInsight.review_id == old_id
            ),
            "new_insights": await count(
                ReviewInsight, ReviewInsight.review_id == new_id
            ),
            "old_issues": await count(ReviewIssue, ReviewIssue.review_id == old_id),
            "new_issues": await count(ReviewIssue, ReviewIssue.review_id == new_id),
            "old_replies": old_reply_statuses,
            "new_replies": new_reply_statuses,
            "old_notifications": sum(
                1 for n in notifications if (n.data or {}).get("review_id") == old_id
            ),
            "new_notifications": sum(
                1 for n in notifications if (n.data or {}).get("review_id") == new_id
            ),
        }


async def _delete_import_session(env: dict, session_id: str) -> None:
    from sqlalchemy import delete

    ConnectImportSession = env["ConnectImportSession"]
    async with env["async_session"]() as db:
        await db.execute(
            delete(ConnectImportSession).where(ConnectImportSession.id == session_id)
        )
        await db.commit()


def _check_review_backfill_policy(
    browser,
    api_url: str,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Historical reviews: stored, no auto ticket/alert/draft; on-demand paths work."""
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    bad_responses: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    page.on(
        "response",
        lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 400 and r.status != 401
        else None,
    )
    web = web_url.rstrip("/")
    api = api_url.rstrip("/")
    channel = fixtures["google_channel_id"]
    failures: list[str] = []
    session_id: str | None = None
    try:
        result = runtime["run"](
            _run_backfill(runtime["env"], fixtures["user_id"], channel)
        )
        session_id = result["session_id"]

        # 1) DB outcomes of the worker handler.
        if not (
            result["stats_old"].get("skipped") == 1
            and result["old_issues"] == 0
            and result["old_replies"] == []
            and result["old_notifications"] == 0
        ):
            failures.append(
                "Historical review got automatic work "
                f"(stats={result['stats_old']}, issues={result['old_issues']}, "
                f"replies={result['old_replies']}, notifications={result['old_notifications']})"
            )
        if not (
            result["stats_new"].get("queued") == 1
            and result["new_issues"] == 1
            and result["new_replies"] == ["pending_approval"]
            and result["new_notifications"] == 1
        ):
            failures.append(
                "Recent review missed automatic work "
                f"(stats={result['stats_new']}, issues={result['new_issues']}, "
                f"replies={result['new_replies']}, notifications={result['new_notifications']})"
            )
        if result["old_messages"] != 1 or result["new_messages"] != 1:
            failures.append(
                "Reviews were not stored as inbound messages "
                f"(old={result['old_messages']}, new={result['new_messages']})"
            )
        if result["old_insights"] != 1 or result["new_insights"] != 1:
            failures.append(
                "Reviews were not mirrored to ReviewInsight within 30s "
                f"(old={result['old_insights']}, new={result['new_insights']})"
            )
        _log(
            f"backfill worker: old stats={result['stats_old']}, "
            f"new stats={result['stats_new']}"
        )

        # 2) UI: the ConnectImportModal shows the new P2 copy.
        _login_web(
            page,
            web,
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        try:
            page.get_by_text(
                "older reviews will not automatically create tickets, alerts or drafts",
                exact=False,
            ).first.wait_for(state="visible", timeout=60000)
        except Exception:  # noqa: BLE001
            failures.append(
                "ConnectImportModal did not show the P2 historical-reviews copy on the dashboard"
            )
        else:
            for label in (
                "No drafts now",
                "New reviews only",
                "Shorter period (last 30 days)",
            ):
                if page.get_by_text(label, exact=False).count() == 0:
                    failures.append(f"ConnectImportModal is missing the option {label!r}")
            page.get_by_role("button", name="Run in background").click()
            _log("ConnectImportModal rendered the P2 copy and the three draft choices")

        # 3) UI: the Reviews inbox shows both reviews (stored, not auto-handled).
        page.goto(
            f"{web}/dashboard/customers?tab=inbox&view=reviews",
            wait_until="domcontentloaded",
            timeout=90000,
        )
        page.locator("#dashboard-sidebar").wait_for(state="visible", timeout=30000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        for label, text in (
            ("historical", result["old_text"]),
            ("recent", result["new_text"]),
        ):
            try:
                page.get_by_text(text, exact=False).first.wait_for(
                    state="visible", timeout=30000
                )
            except Exception:  # noqa: BLE001
                failures.append(
                    f"The {label} review is not visible in the Reviews inbox UI"
                )
        _log("Reviews inbox UI shows the historical and recent reviews")

        # 4) On-demand classify for the historical review (the P2 escape hatch).
        encoded_id = quote(result["old_id"], safe="")
        classify = _browser_fetch(
            page,
            "POST",
            f"/api/v1/channels/{channel}/reviews/{encoded_id}/classify",
        )
        cdata = classify.get("data") or {}
        if not (
            classify["status"] == 200
            and cdata.get("classified") is True
            and cdata.get("ticket_number")
        ):
            failures.append(
                "On-demand classify of a historical review failed: "
                f"{classify['status']} {str(cdata)[:250]}"
            )
        else:
            _log(
                f"on-demand classify created ticket {cdata.get('ticket_number')} "
                "for the historical review"
            )

        # 5) On-demand draft for the same historical review (custom text -> no LLM).
        draft = _browser_fetch(
            page,
            "POST",
            f"/api/v1/channels/{channel}/reviews/generate",
            {
                "review_id": result["old_id"],
                "rating": 1,
                "review_text": result["old_text"],
                "reviewer_name": "E2E Old Guest",
                "custom_text": "E2E manual reply for the 2022 review",
            },
        )
        ddata = draft.get("data") or {}
        if not (draft["status"] == 201 and ddata.get("status") == "pending_approval"):
            failures.append(
                "On-demand draft for the historical review failed: "
                f"{draft['status']} {str(ddata)[:250]}"
            )
        else:
            _log("on-demand draft for the historical review saved as pending_approval")

        if failures:
            raise AssertionError(
                "Review backfill policy failures:\n" + "\n".join(failures)
            )
        if errors:
            raise AssertionError(
                "Browser errors during review backfill check:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
        _log("review backfill policy: historical gate, recent pipeline, UI, classify, draft verified")
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "review-backfill-policy")
        raise
    finally:
        if session_id:
            try:
                runtime["run"](_delete_import_session(runtime["env"], session_id))
            except Exception:  # noqa: BLE001 - cleanup is best effort
                pass
        _close_context(context)
