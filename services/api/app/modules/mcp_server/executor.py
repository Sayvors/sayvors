"""Execute human-approved MCP action requests through existing Sayvors pipelines.

Only rows with ``execution_kind`` set (created by Phase 3 request tools) can
execute. Phase 2 drafts have NULL execution_kind and approve as decision-only
forever. Execution runs on the unified jobs worker (``mcp.execute_action``);
this module is called by that handler, or directly by tests/legacy callers.

Claiming is an atomic conditional UPDATE (queued/approved or a stale
``executing`` claim -> executing), so two concurrent workers can never send
twice. Failures are recorded on the request and an append-only event; nothing
is silently dropped.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update

from .execution import (
    EXECUTION_HEARTBEAT_SECONDS,
    MAX_EXECUTION_ATTEMPTS,
    STALE_EXECUTION_SECONDS,
    claim_or_replay_execution_effect,
    finalize_execution_failed,
    finalize_execution_succeeded,
    mark_execution_effect_succeeded,
    touch_execution_claim,
)

logger = logging.getLogger(__name__)


class ExecutionError(RuntimeError):
    """A safe, user-visible execution failure recorded on the request."""


def _json_safe_result(value) -> dict:
    data = value if isinstance(value, dict) else {"result": value}
    try:
        return json.loads(json.dumps(data, default=str))
    except Exception:  # noqa: BLE001 - never fail a completed action on JSON shape
        return {"result": str(data)[:2000]}


async def _heartbeat_execution_claim(
    *,
    request_id: str,
    tenant_id: str,
    attempt: int,
    claim_lost: asyncio.Event,
) -> None:
    """Keep the approval claim fresh while a slow handler is still running."""
    while True:
        await asyncio.sleep(EXECUTION_HEARTBEAT_SECONDS)
        try:
            from ...database import async_session

            async with async_session() as heartbeat_db:
                still_owned = await touch_execution_claim(
                    heartbeat_db,
                    request_id=request_id,
                    tenant_id=tenant_id,
                    attempt=attempt,
                )
                await heartbeat_db.commit()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - transient DB failure, retry next tick
            logger.exception(
                "MCP execution heartbeat failed request=%s attempt=%s",
                request_id,
                attempt,
            )
            continue
        if not still_owned:
            claim_lost.set()
            logger.warning(
                "MCP execution claim lost while running request=%s attempt=%s",
                request_id,
                attempt,
            )
            return


async def _reload_request(db, request_id: str):
    from .models import McpApprovalRequest

    return (
        await db.execute(
            select(McpApprovalRequest)
            .where(McpApprovalRequest.id == request_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _stop_execution_heartbeat(task: asyncio.Task | None) -> None:
    if task is None or task.done():
        return
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def execute_approved_request(
    db,
    *,
    request_id: str,
    actor_user_id: str | None = None,
    tenant_id: str | None = None,
):
    """Claim and execute one approved action request. Returns the updated row.

    Claims ``approved`` (direct tests/legacy), ``queued`` (normal async path),
    or a stale ``executing`` claim older than ``STALE_EXECUTION_SECONDS`` while
    attempts remain. A live handler heartbeats the claim, terminal updates are
    fenced to the exact attempt number, and a durable effect row prevents a
    recovered attempt from re-sending a non-idempotent provider action. If the
    row is not claimable it is returned unchanged (never executed). When
    ``tenant_id`` is given the lookup is tenant-scoped; the jobs worker always
    passes the job's tenant.
    """
    from .approvals import EXECUTABLE_KINDS, decode_payload
    from .models import McpApprovalEvent, McpApprovalRequest

    now = datetime.now(timezone.utc)
    stale_cutoff = now - timedelta(seconds=STALE_EXECUTION_SECONDS)
    activity = func.coalesce(
        McpApprovalRequest.execution_heartbeat_at,
        McpApprovalRequest.execution_started_at,
    )
    conditions = [
        McpApprovalRequest.id == str(request_id),
        McpApprovalRequest.execution_kind.isnot(None),
        or_(
            McpApprovalRequest.status.in_(("approved", "queued")),
            and_(
                McpApprovalRequest.status == "executing",
                McpApprovalRequest.execution_started_at.isnot(None),
                activity <= stale_cutoff,
                McpApprovalRequest.execution_attempts < MAX_EXECUTION_ATTEMPTS,
            ),
        ),
    ]
    if tenant_id is not None:
        conditions.append(McpApprovalRequest.tenant_id == str(tenant_id))
    claim = await db.execute(
        update(McpApprovalRequest)
        .where(*conditions)
        .values(
            status="executing",
            execution_started_at=now,
            execution_heartbeat_at=now,
            execution_attempts=McpApprovalRequest.execution_attempts + 1,
            updated_at=now,
        )
    )
    if (claim.rowcount or 0) != 1:
        await db.rollback()
        select_conditions = [McpApprovalRequest.id == str(request_id)]
        if tenant_id is not None:
            select_conditions.append(McpApprovalRequest.tenant_id == str(tenant_id))
        row = (
            await db.execute(
                select(McpApprovalRequest).where(*select_conditions)
            )
        ).scalar_one_or_none()
        return row

    select_conditions = [McpApprovalRequest.id == str(request_id)]
    if tenant_id is not None:
        select_conditions.append(McpApprovalRequest.tenant_id == str(tenant_id))
    row = (
        await db.execute(
            select(McpApprovalRequest).where(*select_conditions)
        )
    ).scalar_one()
    tenant_id = row.tenant_id
    row_id = row.id
    kind = row.execution_kind or ""
    target = row.target or {}
    payload = decode_payload(row.payload_encrypted)
    attempt = int(row.execution_attempts or 0)
    db.add(
        McpApprovalEvent(
            request_id=row_id,
            tenant_id=tenant_id,
            action="executing",
            actor_kind="system",
            actor_id=actor_user_id,
            note=(
                f"Attempt {attempt} of {MAX_EXECUTION_ATTEMPTS}"
                if attempt > 1
                else None
            ),
        )
    )
    await db.commit()
    row = await db.get(McpApprovalRequest, row_id)
    if row is None:
        raise ExecutionError("Approval request disappeared during execution.")

    claim_lost = asyncio.Event()
    heartbeat_task = asyncio.create_task(
        _heartbeat_execution_claim(
            request_id=row_id,
            tenant_id=tenant_id,
            attempt=attempt,
            claim_lost=claim_lost,
        ),
        name=f"mcp-exec-lease-{row_id}",
    )
    try:
        handler = _HANDLERS.get(kind)
        if kind not in EXECUTABLE_KINDS or handler is None:
            raise ExecutionError(f"Unsupported execution kind: {kind or 'none'}")
        from .access import check_mcp_access
        from .constants import parse_auth_channel_scope
        from .scope import resolve_target_channel_id

        access = await check_mcp_access(db, tenant_id)
        if not access.allowed:
            raise ExecutionError(access.message)
        requester_scope = parse_auth_channel_scope(row.requester_channel_scope)
        if requester_scope is not None:
            target_channel = await resolve_target_channel_id(
                db, tenant_id, target
            )
            if not target_channel or target_channel not in requester_scope:
                raise ExecutionError(
                    "This request targets a location outside the creating "
                    "connection's location scope."
                )
        mode, stored_result = await claim_or_replay_execution_effect(
            db,
            request_id=row_id,
            tenant_id=tenant_id,
            attempt=attempt,
            kind=kind,
        )
        if mode == "replay":
            result = (
                stored_result
                if isinstance(stored_result, dict)
                else {"result": stored_result}
            )
            logger.info(
                "Replaying recorded MCP action result request=%s attempt=%s",
                row_id,
                attempt,
            )
        else:
            result = await handler(
                db,
                row=row,
                target=target,
                payload=payload,
                actor_user_id=actor_user_id,
            )
            result = _json_safe_result(result)
            await mark_execution_effect_succeeded(
                db,
                request_id=row_id,
                tenant_id=tenant_id,
                attempt=attempt,
                result=result,
            )
        await _stop_execution_heartbeat(heartbeat_task)
        heartbeat_task = None
        if claim_lost.is_set():
            logger.warning(
                "MCP action claim lost while handler ran; discarding result "
                "request=%s attempt=%s",
                row_id,
                attempt,
            )
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
            return await _reload_request(db, row_id)
        finalized = await finalize_execution_succeeded(
            db,
            request_id=row_id,
            tenant_id=tenant_id,
            attempt=attempt,
            result=result,
        )
        if not finalized:
            logger.warning(
                "MCP action claim changed before completion; discarding result "
                "request=%s attempt=%s",
                row_id,
                attempt,
            )
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
            return await _reload_request(db, row_id)
        db.add(
            McpApprovalEvent(
                request_id=row_id,
                tenant_id=tenant_id,
                action="executed",
                actor_kind="system",
                actor_id=actor_user_id,
                note=None,
            )
        )
        await db.commit()
        row = await _reload_request(db, row_id)
        if row is None:
            raise ExecutionError("Approval request disappeared during execution.")
        return row
    except Exception as exc:  # noqa: BLE001 - failure is recorded on the row
        await _stop_execution_heartbeat(heartbeat_task)
        heartbeat_task = None
        message = str(exc) if isinstance(exc, ExecutionError) else (
            f"{type(exc).__name__}: {str(exc)[:400]}"
        )
        logger.warning(
            "MCP action execution failed tenant=%s request=%s kind=%s: %s",
            tenant_id,
            row_id,
            kind,
            exc,
        )
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        if claim_lost.is_set():
            logger.warning(
                "MCP action failed after losing its claim; discarding error "
                "request=%s attempt=%s",
                row_id,
                attempt,
            )
            return await _reload_request(db, row_id)
        finalized = await finalize_execution_failed(
            db,
            request_id=row_id,
            tenant_id=tenant_id,
            attempt=attempt,
            error=message or "Execution failed",
        )
        if not finalized:
            logger.warning(
                "MCP action failure arrived after claim changed; discarding error "
                "request=%s attempt=%s",
                row_id,
                attempt,
            )
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
            return await _reload_request(db, row_id)
        db.add(
            McpApprovalEvent(
                request_id=row_id,
                tenant_id=tenant_id,
                action="failed",
                actor_kind="system",
                actor_id=actor_user_id,
                note=(message or "Execution failed")[:1000],
            )
        )
        await db.commit()
        row = await _reload_request(db, row_id)
        if row is None:
            raise RuntimeError("Approval request disappeared during execution.")
        return row


async def _handler_review_reply_publish(db, *, row, target, payload, actor_user_id):
    from ..analytics.models import ReviewInsight
    from ..channels.google_reviews import GoogleReviewsClient, GoogleReviewsError
    from ..channels.models import Channel, ReviewReply
    from ..channels.reviews_worker import _store_reply_message
    from ..channels.service import decrypt_token
    from ...config import settings

    reply_id = str(target.get("reply_id") or "")
    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Review location not found for this workspace.")
    reply = (
        await db.execute(
            select(ReviewReply).where(
                ReviewReply.id == reply_id,
                ReviewReply.channel_id == channel.id,
            )
        )
    ).scalar_one_or_none()
    if reply is None:
        raise ExecutionError("Review reply not found.")
    if reply.status != "pending_approval":
        raise ExecutionError(f"Reply is not pending approval (status={reply.status}).")
    if settings.GOOGLE_REVIEWS_MOCK:
        raise ExecutionError("Mock mode: connect a real Google Business Profile to publish.")
    access_token = decrypt_token(channel.access_token) if channel.access_token else None
    refresh_token = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access_token and not refresh_token:
        raise ExecutionError("Google account is not connected; reconnect Google first.")
    client = GoogleReviewsClient(access_token or "", refresh_token)
    try:
        if not access_token:
            await client.refresh_access_token()
        await client.reply_to_review(reply.review_id, reply.reply_text)
        state = await client.read_reply_state(reply.review_id)
        if state.get("state") == "rejected":
            reason = "Google rejected the reply"
            if state.get("policy_violation"):
                reason += f": {state['policy_violation']}"
            reply.status = "failed"
            reply.error = reason[:2000]
            reply.google_reply_state = state.get("state")
            await db.commit()
            raise ExecutionError(reason)
        reply.google_reply_state = state.get("state")
        reply.status = "posted"
        reply.error = None
        if state.get("updated_at") is not None:
            reply.replied_at = state["updated_at"]
            reply.reply_external_id = f"google:{state['updated_at'].isoformat()}"
        await _store_reply_message(
            db, channel, reply.review_id, reply.reviewer_name, reply,
            status="sent", handled_by="ai",
        )
        await db.commit()
        try:
            insight = (
                await db.execute(
                    select(ReviewInsight).where(
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.review_id == reply.review_id,
                    )
                )
            ).scalar_one_or_none()
            if insight is not None:
                insight.replied = True
                insight.replied_at = datetime.now(timezone.utc)
                if insight.edited:
                    insight.edited = False
                    insight.edited_at = None
                db.add(insight)
                await db.commit()
        except Exception:  # noqa: BLE001
            await db.rollback()
        # Withdraw duplicate pending/failed drafts for the same review.
        siblings = (
            await db.execute(
                select(ReviewReply).where(
                    ReviewReply.channel_id == channel.id,
                    ReviewReply.review_id == reply.review_id,
                    ReviewReply.status.in_(("pending_approval", "failed")),
                    ReviewReply.id != reply.id,
                )
            )
        ).scalars().all()
        for sibling in siblings:
            sibling.status = "rejected"
            sibling.error = None
        try:
            from ..outbox.service import enqueue_event_in

            await enqueue_event_in(
                db,
                "review.replied",
                {
                    "user_id": row.tenant_id,
                    "channel_id": channel.id,
                    "review_id": reply.review_id,
                    "status": "posted",
                    "replied_at": datetime.now(timezone.utc).isoformat(),
                },
                topic="review-events",
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("MCP review.replied enqueue failed: %s", exc)
        await db.commit()
        return {
            "review_reply_id": reply.id,
            "channel_id": channel.id,
            "google_reply_state": reply.google_reply_state,
        }
    except GoogleReviewsError as exc:
        reply.status = "failed"
        reply.error = str(exc)[:2000]
        await db.commit()
        raise ExecutionError(f"Google rejected publishing: {str(exc)[:300]}") from exc
    finally:
        try:
            await client.close()
        except Exception:  # noqa: BLE001
            pass


async def _owned_review_reply(db, row, target: dict):
    from ..channels.models import Channel, ReviewReply

    reply_id = str(target.get("reply_id") or "")
    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Review location not found for this workspace.")
    reply = (
        await db.execute(
            select(ReviewReply).where(
                ReviewReply.id == reply_id,
                ReviewReply.channel_id == channel.id,
            )
        )
    ).scalar_one_or_none()
    if reply is None:
        raise ExecutionError("Review reply not found.")
    return channel, reply


def _review_reply_client(channel):
    from ...config import settings
    from ..channels.google_reviews import GoogleReviewsClient
    from ..channels.service import decrypt_token

    if settings.GOOGLE_REVIEWS_MOCK:
        raise ExecutionError("Mock mode: connect a real Google Business Profile first.")
    access_token = decrypt_token(channel.access_token) if channel.access_token else None
    refresh_token = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access_token and not refresh_token:
        raise ExecutionError("Google account is not connected; reconnect Google first.")
    client = GoogleReviewsClient(access_token or "", refresh_token)
    return client, access_token


async def _finalize_published_review_reply(
    db,
    *,
    tenant_id: str,
    channel,
    reply,
    state: dict,
    withdraw_siblings: bool = True,
) -> None:
    from ..analytics.models import ReviewInsight
    from ..channels.models import ReviewReply
    from ..channels.reviews_worker import _store_reply_message

    reply.google_reply_state = state.get("state")
    reply.status = "posted"
    reply.error = None
    if state.get("updated_at") is not None:
        reply.replied_at = state["updated_at"]
        reply.reply_external_id = f"google:{state['updated_at'].isoformat()}"
    await _store_reply_message(
        db,
        channel,
        reply.review_id,
        reply.reviewer_name,
        reply,
        status="sent",
        handled_by="ai",
    )
    if withdraw_siblings:
        siblings = (
            await db.execute(
                select(ReviewReply).where(
                    ReviewReply.channel_id == channel.id,
                    ReviewReply.review_id == reply.review_id,
                    ReviewReply.status.in_(("pending_approval", "failed")),
                    ReviewReply.id != reply.id,
                )
            )
        ).scalars().all()
        for sibling in siblings:
            sibling.status = "rejected"
            sibling.error = None
    await db.commit()
    try:
        insight = (
            await db.execute(
                select(ReviewInsight).where(
                    ReviewInsight.channel_id == channel.id,
                    ReviewInsight.review_id == reply.review_id,
                )
            )
        ).scalar_one_or_none()
        if insight is not None:
            insight.replied = True
            insight.replied_at = datetime.now(timezone.utc)
            if insight.edited:
                insight.edited = False
                insight.edited_at = None
            db.add(insight)
            await db.commit()
    except Exception as exc:  # noqa: BLE001 - reply publish already committed
        await db.rollback()
        logger.warning("Review reply insight update failed: %s", exc)
    try:
        from ..outbox.service import enqueue_event_in

        await enqueue_event_in(
            db,
            "review.replied",
            {
                "user_id": tenant_id,
                "channel_id": channel.id,
                "review_id": reply.review_id,
                "status": "posted",
                "replied_at": datetime.now(timezone.utc).isoformat(),
            },
            topic="review-events",
        )
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - broker failure must not fail publish
        logger.warning("MCP review.replied enqueue failed: %s", exc)


async def _handler_review_reply_edit(db, *, row, target, payload, actor_user_id):
    from ..channels.google_reviews import GoogleReviewsError

    channel, reply = await _owned_review_reply(db, row, target)
    if reply.status not in ("pending_approval", "failed", "posted"):
        raise ExecutionError(
            f"Reply cannot be edited in status '{reply.status}'."
        )
    new_text = str(payload.get("reply_text") or "").strip()
    if not new_text:
        raise ExecutionError("No new reply_text is stored on this request.")
    if len(new_text) > 4000:
        raise ExecutionError("reply_text must be at most 4000 characters.")
    old_status = reply.status
    client, access_token = _review_reply_client(channel)
    try:
        if not access_token:
            await client.refresh_access_token()
        await client.reply_to_review(reply.review_id, new_text)
        state = await client.read_reply_state(reply.review_id)
        if state.get("state") == "rejected":
            reason = "Google rejected the reply"
            if state.get("policy_violation"):
                reason += f": {state['policy_violation']}"
            reply.reply_text = new_text
            reply.status = "failed"
            reply.error = reason[:2000]
            reply.google_reply_state = state.get("state")
            await db.commit()
            raise ExecutionError(reason)
        reply.reply_text = new_text
        if old_status == "posted":
            reply.generation_attempt = (reply.generation_attempt or 1) + 1
        await _finalize_published_review_reply(
            db,
            tenant_id=row.tenant_id,
            channel=channel,
            reply=reply,
            state=state,
            withdraw_siblings=False,
        )
        return {
            "review_reply_id": reply.id,
            "channel_id": channel.id,
            "edited": True,
            "google_reply_state": reply.google_reply_state,
            "summary": f"Updated reply to {reply.rating}★ review on Google.",
        }
    except ExecutionError:
        raise
    except GoogleReviewsError as exc:
        reply.reply_text = new_text
        reply.status = "failed"
        reply.error = str(exc)[:2000]
        await db.commit()
        raise ExecutionError(
            f"Google rejected editing the reply: {str(exc)[:300]}"
        ) from exc
    finally:
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001 - close is best effort
            logger.debug("Review reply client close failed: %s", exc)


async def _handler_review_reply_delete(db, *, row, target, payload, actor_user_id):
    from ..channels.google_reviews import GoogleReviewsError

    channel, reply = await _owned_review_reply(db, row, target)
    if reply.status != "posted":
        raise ExecutionError(
            f"Only a reply posted on Google can be deleted (status={reply.status})."
        )
    already_gone = False
    client, access_token = _review_reply_client(channel)
    try:
        if not access_token:
            await client.refresh_access_token()
        try:
            await client.delete_reply(reply.review_id)
        except GoogleReviewsError as exc:
            if getattr(exc, "status_code", None) == 404:
                already_gone = True
            else:
                raise ExecutionError(
                    f"Google could not delete the reply: {str(exc)[:400]}"
                ) from exc
        reply.status = "rejected"
        reply.error = None
        reply.google_reply_state = None
        reply.reply_external_id = None
        reply.replied_at = None
        await db.commit()
        try:
            from ..analytics.models import ReviewInsight

            insight = (
                await db.execute(
                    select(ReviewInsight).where(
                        ReviewInsight.channel_id == channel.id,
                        ReviewInsight.review_id == reply.review_id,
                    )
                )
            ).scalar_one_or_none()
            if insight is not None:
                insight.replied = False
                insight.replied_at = None
                db.add(insight)
                await db.commit()
        except Exception as exc:  # noqa: BLE001 - delete already committed
            await db.rollback()
            logger.warning("Review insight update after delete failed: %s", exc)
        return {
            "review_reply_id": reply.id,
            "channel_id": channel.id,
            "deleted": True,
            "already_gone": already_gone,
            "summary": (
                "Deleted the public Google review reply."
                + (" It was already absent on Google." if already_gone else "")
            ),
        }
    except ExecutionError:
        raise
    except GoogleReviewsError as exc:
        raise ExecutionError(
            f"Google could not delete the reply: {str(exc)[:400]}"
        ) from exc
    finally:
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001 - close is best effort
            logger.debug("Review reply client close failed: %s", exc)


async def _handler_review_reply_batch_publish(
    db, *, row, target, payload, actor_user_id
):
    from ..channels.google_reviews import GoogleReviewsError
    from ..channels.models import Channel, ReviewReply

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Review location not found for this workspace.")
    raw_ids = payload.get("reply_ids") or target.get("reply_ids") or []
    ids = list(
        dict.fromkeys(str(rid).strip() for rid in raw_ids if str(rid).strip())
    )
    if not ids or len(ids) > 10:
        raise ExecutionError("Batch requests must contain 1-10 reply ids.")
    client, access_token = _review_reply_client(channel)
    results: list[dict] = []
    published = failed = skipped = 0
    try:
        if not access_token:
            await client.refresh_access_token()
        for rid in ids:
            reply = (
                await db.execute(
                    select(ReviewReply).where(
                        ReviewReply.id == rid,
                        ReviewReply.channel_id == channel.id,
                    )
                )
            ).scalar_one_or_none()
            if reply is None:
                skipped += 1
                results.append(
                    {"reply_id": rid, "status": "skipped", "reason": "not found"}
                )
                continue
            if reply.status != "pending_approval":
                skipped += 1
                results.append(
                    {
                        "reply_id": rid,
                        "status": "skipped",
                        "reason": f"not pending approval (status={reply.status})",
                    }
                )
                continue
            if not (reply.reply_text or "").strip():
                skipped += 1
                results.append(
                    {
                        "reply_id": rid,
                        "status": "skipped",
                        "reason": "empty reply text",
                    }
                )
                continue
            try:
                await client.reply_to_review(reply.review_id, reply.reply_text)
                state = await client.read_reply_state(reply.review_id)
                if state.get("state") == "rejected":
                    reason = "Google rejected the reply"
                    if state.get("policy_violation"):
                        reason += f": {state['policy_violation']}"
                    reply.status = "failed"
                    reply.error = reason[:2000]
                    reply.google_reply_state = state.get("state")
                    await db.commit()
                    failed += 1
                    results.append(
                        {"reply_id": rid, "status": "failed", "reason": reason}
                    )
                    continue
                await _finalize_published_review_reply(
                    db,
                    tenant_id=row.tenant_id,
                    channel=channel,
                    reply=reply,
                    state=state,
                    withdraw_siblings=True,
                )
                published += 1
                results.append(
                    {
                        "reply_id": rid,
                        "review_id": reply.review_id,
                        "status": "published",
                    }
                )
            except GoogleReviewsError as exc:
                reply.status = "failed"
                reply.error = str(exc)[:2000]
                await db.commit()
                failed += 1
                results.append(
                    {
                        "reply_id": rid,
                        "review_id": reply.review_id,
                        "status": "failed",
                        "reason": str(exc)[:300],
                    }
                )
    finally:
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001 - close is best effort
            logger.debug("Review reply client close failed: %s", exc)
    total = len(ids)
    if published == 0:
        detail = "; ".join(
            f"{item.get('reply_id')}: {item.get('reason') or item.get('status')}"
            for item in results[:5]
        )
        raise ExecutionError(
            f"No review replies were published ({failed} failed, {skipped} skipped). "
            f"{detail}"[:900]
        )
    partial = failed > 0 or skipped > 0
    summary = f"Published {published} of {total} review replies."
    if failed or skipped:
        summary += f" Failed: {failed}; skipped: {skipped}."
    return {
        "published": published,
        "failed": failed,
        "skipped": skipped,
        "partial": partial,
        "results": results,
        "summary": summary,
    }


async def _meta_token(db, tenant_id: str, channel):
    from ..channels.meta.credentials import decrypt_connection_token
    from ..channels.meta.models import MetaAsset, MetaConnection
    from ..channels.meta.service import get_adapter

    provider = channel.platform
    asset_type = "ig_account" if provider == "instagram" else "page"
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id,
                MetaAsset.provider == provider,
                MetaAsset.asset_type == asset_type,
                MetaAsset.external_asset_id == channel.platform_user_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise ExecutionError("Connected Meta asset not found; reconnect the account.")
    if provider == "facebook":
        token = str((asset.asset_metadata or {}).get("page_access_token") or "") or None
        if not token:
            conn = await db.get(MetaConnection, asset.connection_id)
            token = decrypt_connection_token(conn) if conn else None
    else:
        conn = await db.get(MetaConnection, asset.connection_id)
        token = decrypt_connection_token(conn) if conn else None
    if not token:
        raise ExecutionError("Meta access token unavailable; reconnect the account.")
    return get_adapter(provider), token, asset


async def _handler_comment_reply_publish(db, *, row, target, payload, actor_user_id):
    from ..channels.models import Channel, ChannelComment
    from ..channels.meta.providers.base import MetaAPIError
    from ..channels.service import encrypt_message_content

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Channel not found for this workspace.")
    if channel.platform not in ("instagram", "facebook"):
        raise ExecutionError("Only Instagram/Facebook comment replies can be published.")
    comment_id = str(target.get("comment_id") or "")
    text = str(payload.get("text") or "").strip()
    if not comment_id or not text:
        raise ExecutionError("Comment id and reply text are required.")
    parent = (
        await db.execute(
            select(ChannelComment).where(
                ChannelComment.channel_id == channel.id,
                ChannelComment.platform_comment_id == comment_id,
                ChannelComment.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if parent is None:
        raise ExecutionError("Comment not found (it may have been removed).")
    adapter, token, _asset = await _meta_token(db, row.tenant_id, channel)
    try:
        provider_id = await adapter.reply_to_comment(comment_id, token, text)
    except MetaAPIError as exc:
        raise ExecutionError(f"Meta refused the comment reply ({exc.status_code}).") from exc
    row_out = ChannelComment(
        id=str(__import__("uuid").uuid4()),
        channel_id=channel.id,
        platform_comment_id=(str(provider_id)[:200] or None),
        parent_platform_comment_id=comment_id,
        media_id=parent.media_id,
        direction="outbound",
        content=encrypt_message_content(text) or "",
        status="sent",
    )
    db.add(row_out)
    await db.commit()
    try:
        from ..channels.realtime import publish_inbox_event

        await publish_inbox_event(
            row.tenant_id,
            {
                "type": "comment",
                "id": row_out.id,
                "channel_id": channel.id,
                "platform": channel.platform,
                "comment_id": row_out.platform_comment_id,
                "parent_comment_id": comment_id,
                "media_id": row_out.media_id,
                "direction": "outbound",
                "content": text,
                "status": "sent",
            },
        )
    except Exception:  # noqa: BLE001
        pass
    return {
        "channel_comment_id": row_out.id,
        "platform_comment_id": str(provider_id or ""),
        "parent_comment_id": comment_id,
    }


async def _handler_comment_moderation(db, *, row, target, payload, actor_user_id):
    from ..channels.models import Channel, ChannelComment
    from ..channels.meta.providers.base import MetaAPIError

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Channel not found for this workspace.")
    if channel.platform not in ("instagram", "facebook"):
        raise ExecutionError("Only Instagram/Facebook comments can be moderated.")
    action = str(payload.get("action") or "").lower()
    reason = str(payload.get("reason_code") or "").lower()
    if action not in ("hide", "delete"):
        raise ExecutionError("Moderation action must be hide or delete.")
    if reason not in ("spam", "abuse", "harassment", "policy_violation"):
        raise ExecutionError("Moderation requires an allowed abuse reason code.")
    comment_id = str(target.get("comment_id") or "")
    comment = (
        await db.execute(
            select(ChannelComment).where(
                ChannelComment.channel_id == channel.id,
                ChannelComment.platform_comment_id == comment_id,
                ChannelComment.direction == "inbound",
            )
        )
    ).scalar_one_or_none()
    if comment is None:
        raise ExecutionError("Comment not found in this workspace.")
    adapter, token, _asset = await _meta_token(db, row.tenant_id, channel)
    try:
        if action == "hide":
            await adapter.set_comment_hidden(comment_id, token, True)
            comment.hidden = True
        else:
            await adapter.delete_comment(comment_id, token)
            comment.deleted_at = datetime.now(timezone.utc)
    except MetaAPIError as exc:
        raise ExecutionError(f"Meta refused the moderation action ({exc.status_code}).") from exc
    db.add(comment)
    await db.commit()
    return {
        "channel_comment_id": comment.id,
        "platform_comment_id": comment_id,
        "action": action,
        "reason_code": reason,
    }


async def _handler_mention_reply_publish(db, *, row, target, payload, actor_user_id):
    from ..channels.x import mentions as x_mentions

    mention_id = str(target.get("mention_id") or "")
    text = str(payload.get("text") or "").strip()
    if not mention_id or not text:
        raise ExecutionError("Mention id and reply text are required.")
    try:
        mention = await x_mentions.send_reply(
            db, tenant_id=row.tenant_id, mention_id=mention_id, text=text
        )
    except ValueError as exc:
        raise ExecutionError(str(exc)) from exc
    if mention.status != "sent":
        raise ExecutionError(mention.last_error or "X did not confirm the reply.")
    return {
        "mention_id": mention.id,
        "reply_post_id": mention.reply_post_id,
        "status": mention.status,
    }


async def _handler_dm_reply_publish(db, *, row, target, payload, actor_user_id):
    from ..channels.models import Channel, ChannelThread
    from ..channels.schemas import ChannelMessageSend
    from ..channels.service import decrypt_contact_phone, send_message
    from ..users.models import User

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Channel not found for this workspace.")
    thread = (
        await db.execute(
            select(ChannelThread).where(
                ChannelThread.id == str(target.get("thread_id") or ""),
                ChannelThread.channel_id == channel.id,
            )
        )
    ).scalar_one_or_none()
    if thread is None:
        raise ExecutionError("Conversation not found for this workspace.")
    contact = decrypt_contact_phone(thread.contact_phone)
    if not contact:
        raise ExecutionError("Conversation has no recipient identity to send to.")
    text = str(payload.get("text") or "").strip()
    if not text:
        raise ExecutionError("DM reply text is required.")
    actor = await db.get(User, actor_user_id) if actor_user_id else None
    if actor is None:
        raise ExecutionError("Approving user could not be resolved for this send.")
    msg = await send_message(
        channel.id,
        ChannelMessageSend(
            content=text,
            contact_phone=contact,
            contact_name=thread.contact_name,
        ),
        actor,
        db,
    )
    if msg.status == "failed":
        raise ExecutionError(msg.error or "The messaging provider rejected the message.")
    return {
        "message_id": msg.id,
        "platform_message_id": msg.platform_message_id,
        "status": msg.status,
    }


async def _handler_post_publish(db, *, row, target, payload, actor_user_id):
    from ..channels.meta.providers.base import MetaAPIError
    from ..channels.meta.service import get_adapter
    from ..channels.models import Channel
    from ...config import settings

    platform = str(payload.get("platform") or "").lower()
    text = str(payload.get("text") or "").strip()
    image_urls = [str(u) for u in (payload.get("image_urls") or []) if u]
    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Channel not found for this workspace.")
    if platform == "google":
        from ..posts import service as posts_service

        meta = {}
        try:
            import json

            meta = json.loads(channel.metadata_json or "{}")
        except Exception:  # noqa: BLE001
            meta = {}
        listing_id = str(meta.get("location_id") or channel.listing_key or "")
        if not listing_id:
            raise ExecutionError("Google location identity is missing.")
        schedule_at = payload.get("schedule_at")
        data = {
            "listing_id": listing_id,
            "location_name": channel.display_name or "",
            "business_name": str(payload.get("business_name") or "Sayvors"),
            "title": str(payload.get("title") or "")[:500],
            "post_type": str(payload.get("post_type") or "update"),
            "description": text[:1500],
            "image_urls": image_urls[:5],
            "cta_url": payload.get("cta_url"),
        }
        if payload.get("start_date"):
            data["start_date"] = payload["start_date"]
        if payload.get("end_date"):
            data["end_date"] = payload["end_date"]
        try:
            if schedule_at:
                data["action"] = "schedule"
                data["scheduled_on"] = schedule_at
            else:
                data["action"] = "publish"
            result = await posts_service.create_post(db, row.tenant_id, data)
        except ValueError as exc:
            raise ExecutionError(str(exc)) from exc
        post = (result or {}).get("post") or {}
        return {
            "post_id": post.get("id"),
            "status": post.get("status"),
            "platform": "google",
            "scheduled": bool(schedule_at),
        }
    if platform not in ("instagram", "facebook"):
        raise ExecutionError("platform must be google, instagram or facebook.")
    if channel.platform != platform:
        raise ExecutionError("Approval channel does not match the post platform.")
    adapter, token, _asset = await _meta_token(db, row.tenant_id, channel)
    external_id = channel.platform_user_id
    if platform == "instagram":
        if not image_urls:
            raise ExecutionError("Instagram posts require at least one image URL.")
        if not settings.TESTING:
            from ..channels.meta.router import _assert_media_fetchable

            for url in image_urls[:10]:
                await _assert_media_fetchable(url)
        try:
            if len(image_urls) == 1:
                container = await adapter.create_media_container(
                    external_id, token, image_url=image_urls[0], caption=text or None
                )
            else:
                children = [
                    await adapter.create_media_container(
                        external_id, token, image_url=url, is_carousel_item=True
                    )
                    for url in image_urls[:10]
                ]
                container = await adapter.create_carousel_container(
                    external_id, token, children=children, caption=text or None
                )
            media_id = await adapter.publish_media_container(external_id, token, container)
        except MetaAPIError as exc:
            raise ExecutionError(f"Instagram refused the post ({exc.status_code}).") from exc
        if not media_id:
            raise ExecutionError("Instagram returned no media id.")
        return {"platform": "instagram", "media_id": media_id}
    # Facebook Page
    link = payload.get("link")
    try:
        if image_urls:
            if len(image_urls) == 1:
                photo = await adapter.publish_photo(
                    external_id, token, url=image_urls[0], caption=text or None
                )
                post_id = (photo or {}).get("post_id") or (photo or {}).get("id")
            else:
                children = []
                for url in image_urls[:10]:
                    uploaded = await adapter.publish_photo(
                        external_id, token, url=url, published=False
                    )
                    if not (uploaded or {}).get("id"):
                        raise ExecutionError("Facebook refused one of the photos.")
                    children.append(uploaded["id"])
                resp = await adapter.publish_post(
                    external_id, token, message=text or None, attached_media=children
                )
                post_id = (resp or {}).get("id") or (resp or {}).get("post_id")
        else:
            resp = await adapter.publish_post(
                external_id, token, message=text or None, link=link or None
            )
            post_id = (resp or {}).get("id") or (resp or {}).get("post_id")
    except MetaAPIError as exc:
        raise ExecutionError(f"Facebook refused the post ({exc.status_code}).") from exc
    if not post_id:
        raise ExecutionError("Facebook returned no post id.")
    return {"platform": "facebook", "post_id": post_id}


async def _handler_review_request_send(db, *, row, target, payload, actor_user_id):
    from ..analytics import review_requests as rr
    from ..channels.models import Channel

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if channel is None or channel.user_id != row.tenant_id:
        raise ExecutionError("Review location not found for this workspace.")
    if channel.status != "active":
        raise ExecutionError("Google location is not active; reconnect it first.")
    ask_channel = str(payload.get("channel") or "whatsapp").lower()
    if ask_channel not in ("whatsapp", "email", "sms"):
        raise ExecutionError("Unsupported review-request channel.")
    contact = str(payload.get("contact") or "").strip()
    if not contact:
        raise ExecutionError("A recipient contact is required to send a review request.")
    text = str(payload.get("text") or "").strip()
    if not text:
        raise ExecutionError("Review request text is missing.")
    from .approvals import REVIEW_REQUEST_FORBIDDEN_PATTERNS

    lowered = text.lower()
    violations = [
        item for item in REVIEW_REQUEST_FORBIDDEN_PATTERNS if item.lower() in lowered
    ]
    if violations:
        raise ExecutionError(
            "Compliance gate blocked the review request at execution time: "
            + ", ".join(violations[:4])
        )
    review_url = await rr.resolve_review_url(db, row.tenant_id, channel.id)
    if not review_url:
        raise ExecutionError("No Google review link configured for this location.")
    # Drafts/requests now show the public Sayvors share link, while older saved
    # requests still carry the Google composer URL. Replace either with the
    # per-recipient {link} placeholder so create_and_deliver renders a fresh
    # tracked hosted URL for this send.
    share_url = rr.review_share_link(channel.id, channel.user_id)
    body_template = text
    for candidate in (share_url, review_url):
        if candidate and candidate in body_template:
            body_template = body_template.replace(candidate, "{link}")
    if "{link}" not in body_template:
        from ...config import settings

        base = (settings.FRONTEND_URL or "").rstrip("/")
        if base:
            body_template = re.sub(
                re.escape(base) + r"/review/[A-Za-z0-9._~%-]+",
                "{link}",
                body_template,
            )
    if "{link}" not in body_template:
        body_template = body_template + "\n{link}"
    try:
        sent = await rr.create_and_deliver(
            db,
            row.tenant_id,
            channel_id=channel.id,
            contact=contact,
            contact_name=payload.get("contact_name"),
            channel=ask_channel,
            trigger="manual",
            deliver=True,
            subject=payload.get("subject"),
            body=body_template,
        )
    except ValueError as exc:
        raise ExecutionError(str(exc)) from exc
    if sent.status == "failed":
        raise ExecutionError(sent.error or "Review request delivery failed.")
    return {
        "review_request_id": sent.id,
        "status": sent.status,
        "channel": sent.channel,
        "tracked": bool(sent.token),
    }


async def _handler_report_generate(db, *, row, target, payload, actor_user_id):
    from ..reports import service as reports_service

    channel_id = str(target.get("channel_id") or "")
    month_raw = str(payload.get("month") or "")
    try:
        year, month = [int(part) for part in month_raw.split("-")[:2]]
        month_date = datetime(year, month, 1).date()
    except Exception as exc:  # noqa: BLE001
        raise ExecutionError("month must be YYYY-MM.") from exc
    try:
        report = await reports_service.generate_report(
            db,
            row.tenant_id,
            channel_id,
            month_date,
            with_pdf=False,
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, reports_service.ReportNotFound):
            raise ExecutionError("Location not found for this workspace.") from exc
        raise
    return {
        "report_id": report.id,
        "month": report.month.isoformat()[:7] if report.month else None,
        "version": report.version,
        "status": report.status,
    }


async def _google_location_for_update(db, row, target):
    """Resolve the approved request's Google channel and listing id.

    Fails closed rather than letting update_profile save locally without a
    Google push when the connection is expired/disconnected or token-less.
    """
    from ..channels.models import Channel
    from ..locations.service import listing_id_of

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if (
        channel is None
        or channel.user_id != row.tenant_id
        or channel.platform != "google_reviews"
    ):
        raise ExecutionError("Google location not found for this workspace.")
    if channel.status != "active":
        raise ExecutionError(
            "Google location is not active; reconnect Google before updating it."
        )
    if not channel.access_token and not channel.refresh_token:
        raise ExecutionError("Google account is not connected; reconnect Google first.")
    return channel, listing_id_of(channel)


def _google_update_result(out: dict, *, listing_id: str) -> dict:
    """Normalize update_profile output into visible Google publication status."""
    pushed = list(out.get("google_pushed") or [])
    skipped = dict(out.get("google_skipped") or {})
    raw_status = out.get("google_status")
    raw_status = raw_status if isinstance(raw_status, dict) else {}

    statuses: dict[str, dict] = {}
    for section in sorted(set(pushed) | set(skipped)):
        entry = raw_status.get(section)
        if not isinstance(entry, dict):
            base = section.split(".")[0]
            if base != section and isinstance(raw_status.get(base), dict):
                entry = raw_status.get(base)
        if isinstance(entry, dict):
            statuses[section] = {
                "stage": entry.get("stage"),
                "rejection_reason": entry.get("rejection_reason"),
                "update_time": entry.get("update_time"),
            }

    pending = sorted(
        key
        for key, entry in statuses.items()
        if entry.get("stage") in ("pending", "draft")
    )
    accepted = sorted(
        key for key, entry in statuses.items() if entry.get("stage") == "accepted"
    )
    rejected = sorted(
        key for key, entry in statuses.items() if entry.get("stage") == "rejected"
    )

    if skipped and not pushed:
        reasons = "; ".join(f"{key}: {value}" for key, value in skipped.items())
        raise ExecutionError(
            "Saved in Sayvors, but Google did not accept the update "
            f"({reasons[:700]})."
        )

    parts: list[str] = []
    if pushed:
        parts.append("submitted to Google (" + ", ".join(pushed) + ")")
    if pending:
        parts.append("pending on Google review (" + ", ".join(pending) + ")")
    if accepted:
        parts.append("accepted by Google (" + ", ".join(accepted) + ")")
    if rejected:
        parts.append("rejected by Google (" + ", ".join(rejected) + ")")
    if skipped:
        reasons = "; ".join(f"{key}: {value}" for key, value in skipped.items())
        parts.append("skipped by Google (" + reasons[:500] + ")")
    if not pushed and not skipped:
        parts.append("no changes were needed (values already matched)")

    partial = bool((skipped or rejected) and (pushed or pending or accepted))
    summary = "; ".join(parts)
    if partial:
        summary = "Partially applied: " + summary
    return {
        "location_id": listing_id,
        "google_pushed": pushed,
        "google_skipped": skipped,
        "google_status": statuses,
        "pending_google_review": pending,
        "accepted_by_google": accepted,
        "rejected_by_google": rejected,
        "partial": partial,
        "summary": summary,
    }


async def _handler_hours_update(db, *, row, target, payload, actor_user_id):
    from ..locations import service as locations_service

    channel, listing_id = await _google_location_for_update(db, row, target)
    hours = payload.get("hours")
    if not isinstance(hours, dict) or not hours:
        raise ExecutionError("No working-hours changes are stored on this request.")
    if not set(hours) <= {"regular", "special", "more"}:
        raise ExecutionError("Unsupported working-hours field in this request.")
    try:
        out = await locations_service.update_profile(
            db,
            row.tenant_id,
            listing_id,
            description=None,
            categories=None,
            hours=hours,
            service_area=None,
            attributes=None,
        )
    except ValueError as exc:
        raise ExecutionError(str(exc)) from exc
    return _google_update_result(out, listing_id=listing_id)


async def _handler_location_details_update(
    db, *, row, target, payload, actor_user_id
):
    from ..locations import service as locations_service

    channel, listing_id = await _google_location_for_update(db, row, target)
    updates = payload.get("updates")
    if not isinstance(updates, dict) or not updates:
        raise ExecutionError("No location-detail changes are stored on this request.")
    allowed = {
        "name",
        "phone",
        "website",
        "description",
        "categories",
        "service_area",
        "attributes",
        "opening_date",
    }
    if not set(updates) <= allowed:
        raise ExecutionError("Unsupported location-detail field in this request.")
    try:
        out = await locations_service.update_profile(
            db,
            row.tenant_id,
            listing_id,
            description=updates.get("description"),
            categories=updates.get("categories"),
            hours=None,
            service_area=updates.get("service_area"),
            attributes=updates.get("attributes"),
            opening_date=updates.get("opening_date"),
            name=updates.get("name"),
            phone=updates.get("phone"),
            website=updates.get("website"),
        )
    except ValueError as exc:
        raise ExecutionError(str(exc)) from exc
    return _google_update_result(out, listing_id=listing_id)


def _normalise_stored_services(raw) -> list[dict]:
    if not isinstance(raw, list):
        raise ExecutionError("Services payload must be a list.")
    if len(raw) > 100:
        raise ExecutionError("Services payload supports at most 100 entries.")
    out: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ExecutionError(f"services[{index}] must be an object.")
        if set(item) - {"name", "category", "description", "is_offered"}:
            raise ExecutionError(f"services[{index}] has unsupported fields.")
        name = str(item.get("name") or "").strip()
        if not name or len(name) > 200:
            raise ExecutionError(f"services[{index}].name is invalid.")
        key = name.lower()
        if key in seen:
            raise ExecutionError(f"services contains duplicate name '{name[:80]}'.")
        seen.add(key)
        category = str(item.get("category") or "Custom").strip() or "Custom"
        if len(category) > 120:
            raise ExecutionError(f"services[{index}].category is too long.")
        description = item.get("description")
        if description is not None:
            description = str(description).strip() or None
            if description is not None and len(description) > 250:
                raise ExecutionError(f"services[{index}].description is too long.")
        is_offered = item.get("is_offered", True)
        if not isinstance(is_offered, bool):
            raise ExecutionError(f"services[{index}].is_offered must be boolean.")
        out.append(
            {
                "name": name,
                "category": category,
                "description": description,
                "is_offered": is_offered,
            }
        )
    return out


async def _handler_services_update(db, *, row, target, payload, actor_user_id):
    from ..channels.google_services import push_services
    from ..channels.models import BusinessService
    from ..locations import service as locations_service
    from ..profile.facts_store import rebuild_facts_safe

    channel, listing_id = await _google_location_for_update(db, row, target)
    services = _normalise_stored_services(payload.get("services"))

    existing = (
        await db.execute(
            select(BusinessService)
            .where(BusinessService.channel_id == channel.id)
            .order_by(BusinessService.created_at)
        )
    ).scalars().all()
    by_name: dict[str, BusinessService] = {}
    for item in existing:
        key = str(item.name or "").strip().lower()
        if key and key not in by_name:
            by_name[key] = item

    requested_keys: set[str] = set()
    declared_names: list[str] = []
    for item in services:
        key = item["name"].lower()
        requested_keys.add(key)
        declared_names.append(item["name"])
        existing_row = by_name.get(key)
        if existing_row is None:
            db.add(
                BusinessService(
                    channel_id=channel.id,
                    name=item["name"],
                    category=item["category"],
                    description=item["description"],
                    is_offered=item["is_offered"],
                    source="custom",
                    declared=True,
                )
            )
            continue
        existing_row.name = item["name"]
        existing_row.category = item["category"]
        existing_row.description = item["description"]
        existing_row.is_offered = item["is_offered"]
        existing_row.declared = True

    removed: list[str] = []
    for existing_row in existing:
        key = str(existing_row.name or "").strip().lower()
        if key in requested_keys:
            continue
        if existing_row.declared:
            removed.append(str(existing_row.name or ""))
        existing_row.declared = False
        existing_row.is_offered = False
    await db.commit()

    await rebuild_facts_safe(db, row.tenant_id)
    push = await push_services(db, channel)
    pushed = bool(push.get("pushed"))
    push_error = push.get("error")
    skipped = [str(name) for name in (push.get("skipped") or [])]

    no_op_empty = push_error == "no services to publish" and not declared_names
    if not pushed and push_error and not no_op_empty:
        raise ExecutionError(
            "Saved in Sayvors, but Google service push failed: "
            f"{str(push_error)[:500]}"
        )

    google_status_entry = None
    if pushed:
        try:
            await locations_service.invalidate_google_status(channel, listing_id)
            snap = await locations_service.get_google_status(
                db, row.tenant_id, listing_id
            )
            entry = (
                (snap.get("sections") or {}).get("services")
                if isinstance(snap, dict)
                else None
            )
            if isinstance(entry, dict):
                google_status_entry = {
                    "stage": entry.get("stage"),
                    "rejection_reason": entry.get("rejection_reason"),
                    "update_time": entry.get("update_time"),
                }
        except Exception as exc:  # noqa: BLE001 - status read must not undo success
            logger.warning(
                "MCP services Google status read failed tenant=%s channel=%s: %s",
                row.tenant_id,
                channel.id,
                exc,
            )

    stage = (google_status_entry or {}).get("stage")
    pending = ["services"] if stage in ("pending", "draft") else []
    accepted = ["services"] if stage == "accepted" else []
    rejected = ["services"] if stage == "rejected" else []

    parts: list[str] = []
    if pushed:
        parts.append("submitted to Google (services)")
    elif no_op_empty:
        parts.append("no declared services; Google already had none to clear")
    if pending:
        parts.append("pending on Google review (services)")
    if accepted:
        parts.append("accepted by Google (services)")
    if rejected:
        parts.append("rejected by Google (services)")
    if skipped:
        parts.append("skipped by Google (" + ", ".join(skipped[:10]) + ")")
    partial = bool((skipped or rejected) and (pushed or pending or accepted))
    if partial:
        parts.insert(0, "Partially applied")
    summary = "; ".join(parts) or "no changes were needed"
    return {
        "location_id": listing_id,
        "channel_id": channel.id,
        "services_declared": declared_names,
        "services_undeclared": removed,
        "google_pushed": pushed,
        "google_skipped": skipped,
        "google_error": None if pushed else push_error,
        "google_status": (
            {"services": google_status_entry} if google_status_entry else {}
        ),
        "pending_google_review": pending,
        "accepted_by_google": accepted,
        "rejected_by_google": rejected,
        "partial": partial,
        "summary": summary,
    }


async def _handler_guard_restore(db, *, row, target, payload, actor_user_id):
    from ..guard import service as guard_service

    channel, listing_id = await _google_location_for_update(db, row, target)
    fields = payload.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ExecutionError("No restorable fields are stored on this request.")
    change_ids = [
        str(cid) for cid in (payload.get("change_ids") or []) if str(cid).strip()
    ]
    if not change_ids:
        raise ExecutionError("No change ids are stored on this request.")
    try:
        result = await guard_service.restore_changes(
            db,
            tenant_id=row.tenant_id,
            channel=channel,
            fields=fields,
            change_ids=change_ids,
            actor_user_id=actor_user_id,
            request_id=row.id,
        )
    except ValueError as exc:
        raise ExecutionError(str(exc)) from exc
    return {
        "location_id": listing_id,
        "channel_id": channel.id,
        **result,
    }


_MEDIA_CATEGORIES = frozenset(
    {
        "COVER",
        "PROFILE",
        "LOGO",
        "EXTERIOR",
        "INTERIOR",
        "PRODUCT",
        "AT_WORK",
        "FOOD_AND_DRINK",
        "MENU",
        "COMMON_AREA",
        "ROOMS",
        "TEAMS",
        "ADDITIONAL",
    }
)
_MEDIA_MAX_BYTES = 5 * 1024 * 1024


async def _invalidate_google_media_cache(tenant_id: str, channel_id: str) -> None:
    """Best-effort invalidation of cached Google gallery lists for this branch."""
    try:
        from ..redis.client import get_redis

        redis = await get_redis()
        prefix = f"google_media:{tenant_id}:{channel_id}:"
        keys: list[str] = []
        async for key in redis.scan_iter(match=f"{prefix}*", count=100):
            keys.append(key)
            if len(keys) >= 200:
                break
        if keys:
            await redis.delete(*keys)
    except Exception as exc:  # noqa: BLE001 - 30s cache TTL is enough fallback
        logger.debug("Google media cache invalidation skipped: %s", exc)


async def _handler_google_media_add(db, *, row, target, payload, actor_user_id):
    import asyncio

    from ..channels.google_reviews import GoogleReviewsError
    from ...core.pinned_http import fetch_pinned_media
    from ..locations import service as locations_service

    channel, listing_id = await _google_location_for_update(db, row, target)
    url = str(payload.get("source_url") or "").strip()
    category = str(payload.get("category") or "ADDITIONAL").strip().upper()
    description = payload.get("description")
    if description is not None:
        description = str(description).strip()[:1000] or None
    if not url.lower().startswith(("http://", "https://")):
        raise ExecutionError("source_url must be an http(s) URL.")
    if category not in _MEDIA_CATEGORIES:
        raise ExecutionError("Invalid Google media category.")
    try:
        data, fetched_type = await asyncio.to_thread(
            fetch_pinned_media, url, max_bytes=_MEDIA_MAX_BYTES
        )
    except Exception:  # noqa: BLE001 - generic answer, never an SSRF oracle
        raise ExecutionError("Could not fetch source_url.") from None
    if not data:
        raise ExecutionError("Fetched image is empty.")
    ctype = (
        fetched_type
        if str(fetched_type or "").lower().startswith("image/")
        else "image/jpeg"
    )
    client = await locations_service._google_client(db, channel)
    try:
        account_id = channel.platform_user_id or ""

        async def _ref_and_upload() -> str:
            ref = await client.start_media_upload(account_id, listing_id)
            await client.upload_media_bytes(ref, data, ctype)
            return ref

        ref = await _ref_and_upload()
        created = await client.create_location_media(
            account_id,
            listing_id,
            category=category,
            data_ref=ref,
            description=description,
            fresh_data_ref=_ref_and_upload,
        )
    except GoogleReviewsError as exc:
        raise ExecutionError(
            f"Google rejected the media: {str(exc)[:600]}"
        ) from exc
    finally:
        await client.close()

    assoc = created.get("locationAssociation") or {}
    actual = str(assoc.get("category") or "").upper()
    fallback = created.get("categoryFallback")
    wanted = "PROFILE" if category == "LOGO" else category
    if category in ("COVER", "PROFILE", "LOGO") and (
        fallback or actual != wanted
    ):
        if not fallback:
            fallback = {
                "requested": wanted,
                "used": actual or "ADDITIONAL",
                "reason": (
                    "Google did not apply this photo as the requested "
                    "cover/profile; it was saved to the gallery instead."
                ),
            }
        created["categoryFallback"] = fallback
    await _invalidate_google_media_cache(row.tenant_id, channel.id)
    media = {
        "name": created.get("name") or "",
        "mediaFormat": created.get("mediaFormat"),
        "category": assoc.get("category"),
        "googleUrl": created.get("googleUrl"),
        "thumbnailUrl": created.get("thumbnailUrl"),
        "description": created.get("description"),
        "createTime": created.get("createTime"),
    }
    summary = f"Added {actual or category} media to Google."
    if fallback:
        summary += (
            f" Requested {fallback.get('requested') or wanted} but Google "
            f"placed it in {fallback.get('used') or 'ADDITIONAL'}."
        )
    return {
        "added": True,
        "channel_id": channel.id,
        "location_id": listing_id,
        "media": media,
        "category_fallback": fallback,
        "summary": summary,
    }


async def _handler_google_media_delete(db, *, row, target, payload, actor_user_id):
    from ..channels.google_reviews import GoogleReviewsClient, GoogleReviewsError
    from ..locations import service as locations_service

    channel, listing_id = await _google_location_for_update(db, row, target)
    media_name = str(payload.get("media_name") or "").strip()
    if "/media/" not in media_name or any(
        ch.isspace() for ch in media_name
    ):
        raise ExecutionError("A full Google media resource name is required.")
    try:
        _, _, parent = GoogleReviewsClient._normalize_parent(
            channel.platform_user_id or "", listing_id
        )
    except GoogleReviewsError as exc:
        raise ExecutionError(str(exc)[:400]) from exc
    if not media_name.startswith(parent + "/media/"):
        raise ExecutionError("Media does not belong to this location.")
    client = await locations_service._google_client(db, channel)
    try:
        await client.delete_media(media_name)
    except GoogleReviewsError as exc:
        raise ExecutionError(
            f"Google could not delete the media: {str(exc)[:600]}"
        ) from exc
    finally:
        await client.close()
    await _invalidate_google_media_cache(row.tenant_id, channel.id)
    return {
        "deleted": True,
        "channel_id": channel.id,
        "location_id": listing_id,
        "media_name": media_name,
        "summary": "Deleted media from Google.",
    }


async def _handler_google_post_update(db, *, row, target, payload, actor_user_id):
    from ..posts import service as posts_service

    post_id = str(target.get("post_id") or payload.get("post_id") or "").strip()
    data = payload.get("data")
    if not post_id or not isinstance(data, dict) or not data:
        raise ExecutionError("This update request has no post fields to apply.")
    try:
        out = await posts_service.update_google_post(
            db, row.tenant_id, post_id, data
        )
    except (ValueError, RuntimeError) as exc:
        raise ExecutionError(str(exc)[:700]) from exc
    post = out.get("post") if isinstance(out.get("post"), dict) else {}
    return {
        "post_id": post_id,
        "google_published": bool(out.get("google_published")),
        "post": post,
        "summary": f"Updated Google post {post.get('id') or post_id}.",
    }


async def _handler_google_post_delete(db, *, row, target, payload, actor_user_id):
    from ..posts import service as posts_service

    post_id = str(target.get("post_id") or payload.get("post_id") or "").strip()
    if not post_id:
        raise ExecutionError("This delete request has no post id.")
    try:
        await posts_service.delete_google_post(db, row.tenant_id, post_id)
    except (ValueError, RuntimeError) as exc:
        raise ExecutionError(str(exc)[:700]) from exc
    return {
        "deleted": True,
        "post_id": post_id,
        "summary": "Deleted the Google post from Google and Sayvors.",
    }


async def _handler_competitor_refresh(db, *, row, target, payload, actor_user_id):
    import json

    from ..analytics import competitors
    from ..billing.entitlements import get_entitlements
    from ..channels.models import Channel

    ent = await get_entitlements(row.tenant_id, db)
    if not ent.has_feature("benchmark_external"):
        raise ExecutionError(
            "External competitor monitoring is no longer enabled for this plan."
        )
    if not competitors.places_configured():
        raise ExecutionError(
            "GOOGLE_PLACES_API_KEY is not configured on this deployment."
        )
    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if (
        channel is None
        or channel.user_id != row.tenant_id
        or channel.platform != "google_reviews"
    ):
        raise ExecutionError("Google location not found for this workspace.")
    if channel.status != "active":
        raise ExecutionError(
            "Google location is not active; reconnect Google before refreshing competitors."
        )
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    name = channel.display_name or channel.listing_key or channel.id
    address = meta.get("address")
    category = meta.get("category")
    out = await competitors.refresh_external_peers(
        db,
        row.tenant_id,
        name=name,
        address=address,
        category=category,
    )
    if not out.get("configured"):
        raise ExecutionError(
            str(out.get("reason") or "Competitor refresh is not configured.")
        )
    if out.get("reason"):
        raise ExecutionError(f"Competitor refresh failed: {out['reason']}")
    inserted = int(out.get("inserted") or 0)
    changes = int(out.get("changes") or 0)
    summary = f"Refreshed {inserted} competitor peer(s) from Google Places."
    if changes:
        summary += f" Detected {changes} competitor field change(s)."
    return {
        "refreshed": True,
        "inserted": inserted,
        "changes": changes,
        "channel_id": channel.id,
        "location_id": meta.get("location_id") or channel.listing_key or channel.id,
        "summary": summary,
    }


async def _handler_google_action_link_create(
    db, *, row, target, payload, actor_user_id
):
    from ..channels.google_place_actions import PLACE_ACTION_TYPES, open_client
    from ..channels.google_reviews import GoogleReviewsError

    channel, listing_id = await _google_location_for_update(db, row, target)
    uri = str(payload.get("uri") or "").strip()
    action_type = str(payload.get("place_action_type") or "").strip().upper()
    if not uri.lower().startswith(("http://", "https://")):
        raise ExecutionError("uri must be an http(s) URL.")
    if action_type not in PLACE_ACTION_TYPES:
        raise ExecutionError("Invalid place_action_type.")
    client = await open_client(db, channel)
    try:
        created = await client.create_place_action_link(
            listing_id,
            uri=uri,
            place_action_type=action_type,
            is_preferred=bool(payload.get("is_preferred")),
        )
    except GoogleReviewsError as exc:
        raise ExecutionError(
            f"Google rejected the action link: {str(exc)[:600]}"
        ) from exc
    finally:
        await client.close()
    return {
        "created": True,
        "channel_id": channel.id,
        "location_id": listing_id,
        "action_link": created,
        "summary": f"Added {action_type} action link on Google.",
    }


async def _handler_google_action_link_update(
    db, *, row, target, payload, actor_user_id
):
    from ..channels.google_place_actions import open_client
    from ..channels.google_reviews import GoogleReviewsError

    channel, listing_id = await _google_location_for_update(db, row, target)
    name = str(payload.get("action_link_name") or "").strip()
    lid = str(listing_id or "").split("/")[-1]
    prefix = f"locations/{lid}/placeActionLinks/"
    if not name.startswith(prefix) or "/" in name[len(prefix):]:
        raise ExecutionError("Action link does not belong to this location.")
    updates = payload.get("updates")
    if not isinstance(updates, dict) or not updates:
        raise ExecutionError("This update request has no fields to apply.")
    allowed = {"uri", "place_action_type", "is_preferred", "is_disabled"}
    if set(updates) - allowed:
        raise ExecutionError("Unsupported action-link update field.")
    client = await open_client(db, channel)
    try:
        updated = await client.update_place_action_link(
            name,
            uri=updates.get("uri"),
            place_action_type=updates.get("place_action_type"),
            is_preferred=updates.get("is_preferred"),
            is_disabled=updates.get("is_disabled"),
        )
    except GoogleReviewsError as exc:
        raise ExecutionError(
            f"Google rejected the action-link update: {str(exc)[:600]}"
        ) from exc
    finally:
        await client.close()
    return {
        "updated": True,
        "channel_id": channel.id,
        "location_id": listing_id,
        "action_link": updated,
        "summary": f"Updated Google action link {name}.",
    }


async def _handler_google_action_link_delete(
    db, *, row, target, payload, actor_user_id
):
    from ..channels.google_place_actions import open_client
    from ..channels.google_reviews import GoogleReviewsError

    channel, listing_id = await _google_location_for_update(db, row, target)
    name = str(payload.get("action_link_name") or "").strip()
    lid = str(listing_id or "").split("/")[-1]
    prefix = f"locations/{lid}/placeActionLinks/"
    if not name.startswith(prefix) or "/" in name[len(prefix):]:
        raise ExecutionError("Action link does not belong to this location.")
    already_gone = False
    client = await open_client(db, channel)
    try:
        try:
            await client.delete_place_action_link(name)
        except GoogleReviewsError as exc:
            if getattr(exc, "status_code", None) == 404:
                already_gone = True
            else:
                raise ExecutionError(
                    f"Google could not delete the action link: {str(exc)[:500]}"
                ) from exc
    finally:
        await client.close()
    return {
        "deleted": True,
        "already_gone": already_gone,
        "channel_id": channel.id,
        "location_id": listing_id,
        "action_link_name": name,
        "summary": (
            "Deleted the Google action link."
            + (" It was already absent on Google." if already_gone else "")
        ),
    }


async def _handler_google_open_override(
    db, *, row, target, payload, actor_user_id
):
    from ..channels.google_reviews import GoogleReviewsError
    from ..locations import service as locations_service
    from ..locations import google_status

    status = str(payload.get("status") or "").strip().upper()
    if status not in ("OPEN", "CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY"):
        raise ExecutionError("Unsupported open status.")
    if status == "CLOSED_PERMANENTLY" and payload.get("confirm_permanent") is not True:
        raise ExecutionError(
            "Permanent closure requires confirm_permanent=true in the request."
        )
    channel, listing_id = await _google_location_for_update(db, row, target)
    client = await locations_service._google_client(db, channel)
    try:
        await client.patch_location(
            listing_id, {"openInfo": {"status": status}}, "openInfo.status"
        )
    except GoogleReviewsError as exc:
        raise ExecutionError(
            f"Google rejected the open-status change: {str(exc)[:600]}"
        ) from exc
    finally:
        await client.close()
    try:
        from ..guard.models import GuardState

        state = (
            await db.execute(
                select(GuardState).where(GuardState.channel_id == channel.id)
            )
        ).scalar_one_or_none()
        if state is not None and isinstance(state.fields, dict) and state.fields:
            snapshot = dict(state.fields)
            snapshot["open_status"] = status
            state.fields = snapshot
            state.next_check_at = datetime.now(timezone.utc)
            db.add(state)
            await db.commit()
    except Exception as exc:  # noqa: BLE001 - snapshot sync is best effort
        await db.rollback()
        logger.warning("Guard snapshot open_status sync failed: %s", exc)
    try:
        await google_status.invalidate(channel, listing_id)
    except Exception as exc:  # noqa: BLE001 - cache TTL fallback
        logger.debug("Google status cache invalidate failed: %s", exc)
    return {
        "channel_id": channel.id,
        "location_id": listing_id,
        "open_status": status,
        "summary": f"Updated Google open status to {status}.",
    }


async def _handler_local_rank_scan(db, *, row, target, payload, actor_user_id):
    from ..channels.models import Channel
    from ..local_rank import service as local_rank_service

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if (
        channel is None
        or channel.user_id != row.tenant_id
        or channel.platform != "google_reviews"
    ):
        raise ExecutionError("Google location not found for this workspace.")
    keyword = str(payload.get("keyword") or "").strip()[:120]
    try:
        grid_size = int(payload.get("grid_size") or 5)
    except (TypeError, ValueError):
        grid_size = 5
    try:
        run = await local_rank_service.run_grid(
            db,
            row.tenant_id,
            channel,
            keyword,
            grid_size=grid_size,
        )
    except ValueError as exc:
        raise ExecutionError(str(exc)[:400]) from exc
    month_requests = await local_rank_service.month_requests(db, row.tenant_id)
    return {
        "run_id": run.id,
        "channel_id": channel.id,
        "keyword": run.keyword,
        "grid_size": run.grid_size,
        "avg_rank": run.avg_rank,
        "top3_share": run.top3_share,
        "found_share": run.found_share,
        "status": run.status,
        "source": run.source,
        "cost_requests": run.cost_requests,
        "month_requests": month_requests,
        "summary": (
            f"Local rank scan completed: {run.keyword!r} {run.grid_size}x{run.grid_size} "
            f"avg rank {run.avg_rank if run.avg_rank is not None else '-'} "
            f"({run.status})."
        ),
    }


async def _handler_ai_visibility_scan(db, *, row, target, payload, actor_user_id):
    from ..ai_visibility import service as visibility_service
    from ..channels.models import Channel
    from ..users.models import User

    channel = await db.get(Channel, str(target.get("channel_id") or ""))
    if (
        channel is None
        or channel.user_id != row.tenant_id
        or channel.platform != "google_reviews"
    ):
        raise ExecutionError("Google location not found for this workspace.")
    actor = await db.get(User, actor_user_id) if actor_user_id else None
    owner = actor or await db.get(User, row.tenant_id)
    locale = "ar" if str(getattr(owner, "language", "") or "").lower() == "ar" else "en"
    depth = str(payload.get("depth") or "quick").strip().lower()
    prompt_id = str(payload.get("prompt_id") or "").strip() or None
    prompt_text = payload.get("prompt")
    try:
        run, prompt = await visibility_service.start_mcp_scan(
            db,
            row.tenant_id,
            channel.id,
            prompt_id=prompt_id,
            prompt_text=str(prompt_text) if prompt_text is not None else None,
            depth=depth,
            locale=locale,
            created_by=str(actor_user_id or "mcp"),
        )
    except visibility_service.OwnedChannelRequired as exc:
        raise ExecutionError("Google location not found for this workspace.") from exc
    except visibility_service.PromptNotOwned as exc:
        raise ExecutionError("Prompt was not found for this location.") from exc
    except visibility_service.PromptInactive as exc:
        raise ExecutionError("This visibility prompt is archived/inactive.") from exc
    except visibility_service.ResearchQuotaExceeded as exc:
        raise ExecutionError(str(exc)[:400]) from exc
    except visibility_service.ResearchFeatureDisabled as exc:
        raise ExecutionError(str(exc)[:400]) from exc
    except visibility_service.ResearchCreditsUnavailable as exc:
        raise ExecutionError(str(exc)[:400]) from exc
    except visibility_service.InsufficientResearchCredits as exc:
        raise ExecutionError(
            "Insufficient AI credits for an AI visibility scan. Top up in Billing."
        ) from exc
    except visibility_service.RetryCooldown as exc:
        raise ExecutionError(
            "This prompt was scanned moments ago; wait a few seconds and try again."
        ) from exc
    except visibility_service.RetryLimitReached as exc:
        raise ExecutionError(
            "Hourly retry limit for this prompt reached; try again later."
        ) from exc
    except ValueError as exc:
        raise ExecutionError(str(exc)[:400]) from exc
    return {
        "run_id": run.id,
        "prompt_id": prompt.id,
        "prompt_title": prompt.title,
        "status": run.status,
        "depth": run.research_depth,
        "channel_id": channel.id,
        "locale": run.locale,
        "summary": (
            f"AI visibility scan queued for prompt {prompt.title!r} "
            f"({run.research_depth}); run id {run.id}."
        ),
    }


_HANDLERS = {
    "review_reply_publish": _handler_review_reply_publish,
    "comment_reply_publish": _handler_comment_reply_publish,
    "comment_moderation": _handler_comment_moderation,
    "mention_reply_publish": _handler_mention_reply_publish,
    "dm_reply_publish": _handler_dm_reply_publish,
    "post_publish": _handler_post_publish,
    "review_request_send": _handler_review_request_send,
    "report_generate": _handler_report_generate,
    "hours_update": _handler_hours_update,
    "location_details_update": _handler_location_details_update,
    "services_update": _handler_services_update,
    "guard_restore": _handler_guard_restore,
    "google_media_add": _handler_google_media_add,
    "google_media_delete": _handler_google_media_delete,
    "google_post_update": _handler_google_post_update,
    "google_post_delete": _handler_google_post_delete,
    "competitor_refresh": _handler_competitor_refresh,
    "review_reply_edit": _handler_review_reply_edit,
    "review_reply_delete": _handler_review_reply_delete,
    "review_reply_batch_publish": _handler_review_reply_batch_publish,
    "google_action_link_create": _handler_google_action_link_create,
    "google_action_link_update": _handler_google_action_link_update,
    "google_action_link_delete": _handler_google_action_link_delete,
    "google_open_override": _handler_google_open_override,
    "local_rank_scan": _handler_local_rank_scan,
    "ai_visibility_scan": _handler_ai_visibility_scan,
}
