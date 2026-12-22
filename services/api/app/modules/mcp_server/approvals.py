"""Approval request storage and decisions for MCP draft tools (Phase 2).

Draft tools create encrypted, tenant-scoped ``mcp_approval_requests`` rows and
append-only ``mcp_approval_events``. Only a logged-in Sayvors user with the
matching domain permission can decide a request; MCP credentials can never
approve their own drafts. Phase 2 records decisions only - executing a send
or publish happens in Phase 3 after a fresh approval.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .constants import DRAFT_SCOPE, PUBLISH_SCOPE

logger = logging.getLogger(__name__)

KINDS: tuple[str, ...] = (
    # Phase 2 drafts (decision-only)
    "dm_reply",
    "comment_reply",
    "mention_reply",
    "review_request",
    "content_calendar",
    "campaign_pack",
    # Phase 3 executable action requests
    "review_reply_publish",
    "comment_reply_publish",
    "comment_moderation",
    "mention_reply_publish",
    "dm_reply_publish",
    "post_publish",
    "review_request_send",
    "report_generate",
    # Phase 3 follow-up: approval-gated Google Business Profile updates
    "hours_update",
    "location_details_update",
    "services_update",
    "guard_restore",
    "google_media_add",
    "google_media_delete",
    "google_post_update",
    "google_post_delete",
    "competitor_refresh",
    "review_reply_edit",
    "review_reply_delete",
    "review_reply_batch_publish",
    "google_action_link_create",
    "google_action_link_update",
    "google_action_link_delete",
    "google_open_override",
    "local_rank_scan",
    "ai_visibility_scan",
)

EXECUTABLE_KINDS: frozenset[str] = frozenset(
    {
        "review_reply_publish",
        "comment_reply_publish",
        "comment_moderation",
        "mention_reply_publish",
        "dm_reply_publish",
        "post_publish",
        "review_request_send",
        "report_generate",
        "hours_update",
        "location_details_update",
        "services_update",
        "guard_restore",
        "google_media_add",
        "google_media_delete",
        "google_post_update",
        "google_post_delete",
        "competitor_refresh",
        "review_reply_edit",
        "review_reply_delete",
        "review_reply_batch_publish",
        "google_action_link_create",
        "google_action_link_update",
        "google_action_link_delete",
        "google_open_override",
        "local_rank_scan",
        "ai_visibility_scan",
    }
)

KIND_LABELS = {
    "dm_reply": "Direct message reply draft",
    "comment_reply": "Comment reply draft",
    "mention_reply": "X mention reply draft",
    "review_request": "Review request draft",
    "content_calendar": "Content calendar",
    "campaign_pack": "Campaign pack",
    "review_reply_publish": "Publish review reply",
    "comment_reply_publish": "Publish comment reply",
    "comment_moderation": "Moderate comment",
    "mention_reply_publish": "Publish X mention reply",
    "dm_reply_publish": "Send DM reply",
    "post_publish": "Publish post",
    "review_request_send": "Send review request",
    "report_generate": "Generate monthly report",
    "hours_update": "Update working hours",
    "location_details_update": "Update location details",
    "services_update": "Update services",
    "guard_restore": "Restore Google Business Profile changes",
    "google_media_add": "Add Google media",
    "google_media_delete": "Delete Google media",
    "google_post_update": "Update Google post",
    "google_post_delete": "Delete Google post",
    "competitor_refresh": "Refresh competitor peers",
    "review_reply_edit": "Edit Google review reply",
    "review_reply_delete": "Delete Google review reply",
    "review_reply_batch_publish": "Publish review replies (batch)",
    "google_action_link_create": "Add Google action link",
    "google_action_link_update": "Update Google action link",
    "google_action_link_delete": "Delete Google action link",
    "google_open_override": "Change Google open/closed status",
    "local_rank_scan": "Run local rank-grid scan",
    "ai_visibility_scan": "Run AI visibility scan",
}

PERMISSION_BY_KIND = {
    "dm_reply": "inbox.reply",
    "comment_reply": "channels.edit",
    "mention_reply": "channels.edit",
    "review_request": "reviews.reply",
    "content_calendar": "posts.publish",
    "campaign_pack": "posts.publish",
    "review_reply_publish": "reviews.publish",
    "comment_reply_publish": "channels.edit",
    "comment_moderation": "channels.edit",
    "mention_reply_publish": "channels.edit",
    "dm_reply_publish": "inbox.reply",
    "post_publish": "posts.publish",
    "review_request_send": "reviews.reply",
    "report_generate": "analytics.view",
    "hours_update": "locations.manage",
    "location_details_update": "locations.manage",
    "services_update": "channels.edit",
    "guard_restore": "locations.manage",
    "google_media_add": "channels.edit",
    "google_media_delete": "channels.edit",
    "google_post_update": "posts.create",
    "google_post_delete": "posts.publish",
    "competitor_refresh": "analytics.view",
    "review_reply_edit": "reviews.publish",
    "review_reply_delete": "reviews.publish",
    "review_reply_batch_publish": "reviews.publish",
    "google_action_link_create": "locations.manage",
    "google_action_link_update": "locations.manage",
    "google_action_link_delete": "locations.manage",
    "google_open_override": "locations.manage",
    "local_rank_scan": "channels.edit",
    "ai_visibility_scan": "ai.edit",
}

# Only single-text drafts can be edited in the approvals UI before approval.
# Multi-section packs must be regenerated if the user wants different copy.
EDITABLE_KINDS = frozenset(
    {"dm_reply", "comment_reply", "mention_reply", "review_request"}
)

# Compliance patterns re-checked at request creation and execution time.
REVIEW_REQUEST_FORBIDDEN_PATTERNS = (
    "discount",
    "coupon",
    "voucher",
    "free ",
    "freebie",
    "gift",
    "reward",
    "cashback",
    "only if",
    "if you enjoyed",
    "if you're happy",
    "if you are happy",
    "5-star",
    "5 star",
    "five star",
    "positive review",
    "quota",
    "خصم",
    "قسيمة",
    "كوبون",
    "مجاني",
    "هدية",
    "مكافأة",
    "إذا أعجبتك",
    "اذا اعجبتك",
    "إذا كنت راضي",
    "إذا كنت راضياً",
    "فلترة",
)


def encode_payload(payload: dict) -> str:
    from ..channels.service import encrypt_message_content

    raw = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
    encrypted = encrypt_message_content(raw)
    if not encrypted:
        raise RuntimeError("Could not encrypt approval draft payload")
    return encrypted


def decode_payload(encrypted: str | None) -> dict:
    from ..channels.service import decrypt_message_content

    raw = decrypt_message_content(encrypted)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("MCP approval payload could not be decoded as JSON")
        return {}
    return data if isinstance(data, dict) else {}


def _target_channel_ids(target: dict | None) -> list[str]:
    target = target or {}
    out: list[str] = []
    for key in ("channel_id", "location_id"):
        value = target.get(key)
        if isinstance(value, str) and value and value not in out:
            out.append(value)
    return out


def can_view(ctx, target: dict | None) -> bool:
    """A member may view a draft only when its branch is visible to them."""
    for channel_id in _target_channel_ids(target):
        level = ctx.channel_level(channel_id)
        if level == "none":
            return False
    return True


def can_decide(ctx, kind: str, target: dict | None) -> bool:
    perm = PERMISSION_BY_KIND.get(kind)
    if not perm or not ctx.has(perm):
        return False
    needed = "view" if kind == "report_generate" else "edit"
    for channel_id in _target_channel_ids(target):
        level = ctx.channel_level(channel_id)
        if level == "none" or (needed == "edit" and level != "edit"):
            return False
    return True


def serialize_request(ctx, row) -> dict:
    payload = decode_payload(row.payload_encrypted)
    return {
        "id": row.id,
        "kind": row.kind,
        "kind_label": KIND_LABELS.get(row.kind, row.kind),
        "status": row.status,
        "target": row.target or {},
        "title": payload.get("title") or KIND_LABELS.get(row.kind, row.kind),
        "text": payload.get("text"),
        "sections": payload.get("sections") or [],
        "citations": payload.get("citations") or [],
        "warnings": payload.get("warnings") or [],
        "reviewer_note": payload.get("reviewer_note"),
        "editable": row.kind in EDITABLE_KINDS and row.status == "pending",
        "can_decide": row.status == "pending" and can_decide(ctx, row.kind, row.target),
        "execution_kind": row.execution_kind,
        "executable": row.execution_kind is not None,
        "will_execute": row.execution_kind is not None and row.status == "pending",
        "execution_attempts": int(row.execution_attempts or 0),
        "executed_at": row.executed_at.isoformat() if row.executed_at else None,
        "result_ref": row.result_ref,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decided_by": row.decided_by,
        "decision_note": row.decision_note,
        "executed_at": row.executed_at.isoformat() if row.executed_at else None,
        "error": row.error,
        "idempotency_key": row.idempotency_key,
    }


ACTIVE_DEDUPE_STATUSES = ("pending", "approved", "queued", "executing")


def _request_dedupe_hash(
    *,
    kind: str,
    target: dict,
    payload: dict,
    execution_kind: str | None,
    scope: list[str] | None,
) -> str:
    """Stable fingerprint for default (keyless) active-request dedupe."""
    canonical = json.dumps(
        {
            "kind": kind,
            "target": target or {},
            "payload": payload or {},
            "execution_kind": execution_kind,
            "scope": sorted(scope) if scope is not None else None,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def create_request(
    db,
    *,
    tenant_id: str,
    kind: str,
    target: dict,
    payload: dict,
    idempotency_key: str | None = None,
    execution_kind: str | None = None,
    actor_kind: str = "mcp",
    actor_id: str | None = None,
    actor_client_id: str | None = None,
):
    """Persist one draft approval request. Returns ``(row, created)``.

    An ``idempotency_key`` replays the same tenant-scoped draft (same kind and
    target) instead of creating a duplicate; reusing a key for a different
    kind/target raises ``ValueError``. Independently of the client key, an
    identical request (same kind/target/payload/scope) that is still active
    (pending/approved/queued/executing) is also returned instead of inserting
    a second approval row, so an MCP client that omits the optional key cannot
    flood the queue with duplicate sends. Terminal rows leave the partial
    unique index, allowing a legitimate later repeat. The unique indexes are
    the race arbiters for concurrent retries.
    """
    from .models import McpApprovalEvent, McpApprovalRequest

    if kind not in KINDS:
        raise ValueError("Unsupported approval kind.")
    if execution_kind is not None and execution_kind not in EXECUTABLE_KINDS:
        raise ValueError("Unsupported execution kind.")
    key = (idempotency_key or "").strip() or None
    if key is not None and len(key) > 80:
        raise ValueError("idempotency_key must be at most 80 characters.")
    if key is not None:
        existing = (
            await db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.tenant_id == tenant_id,
                    McpApprovalRequest.idempotency_key == key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if (
                existing.kind != kind
                or (existing.target or {}) != (target or {})
                or (existing.execution_kind or None) != (execution_kind or None)
            ):
                raise ValueError(
                    "idempotency_key was already used for a different draft."
                )
            return existing, False

    from .auth import current_channel_scope

    scope = current_channel_scope()
    scope_list = sorted(scope) if scope is not None else None
    # Explicit distinct idempotency keys are caller-controlled intents and
    # keep their existing behaviour; the server fingerprint applies only to
    # keyless calls so a double-submitted tool call cannot flood the queue.
    dedupe_hash = (
        _request_dedupe_hash(
            kind=kind,
            target=target or {},
            payload=payload or {},
            execution_kind=execution_kind,
            scope=scope_list,
        )
        if key is None
        else None
    )
    if dedupe_hash is not None:
        existing_active = (
            await db.execute(
                select(McpApprovalRequest).where(
                    McpApprovalRequest.tenant_id == tenant_id,
                    McpApprovalRequest.dedupe_hash == dedupe_hash,
                    McpApprovalRequest.status.in_(ACTIVE_DEDUPE_STATUSES),
                )
            )
        ).scalar_one_or_none()
        if existing_active is not None:
            return existing_active, False

    row = McpApprovalRequest(
        tenant_id=tenant_id,
        kind=kind,
        target=target or {},
        payload_encrypted=encode_payload(payload),
        status="pending",
        scope_required=PUBLISH_SCOPE if execution_kind else DRAFT_SCOPE,
        idempotency_key=key,
        dedupe_hash=dedupe_hash,
        execution_kind=execution_kind,
        created_by_kind=(actor_kind or "mcp")[:16],
        created_by_id=actor_id,
        created_by_client_id=actor_client_id,
        requester_channel_scope=scope_list,
    )
    db.add(row)
    try:
        await db.flush()
        db.add(
            McpApprovalEvent(
                request_id=row.id,
                tenant_id=tenant_id,
                action="created",
                actor_kind=(actor_kind or "mcp")[:16],
                actor_id=actor_id,
                note=None,
            )
        )
        await db.commit()
        await db.refresh(row)
        return row, True
    except IntegrityError:
        await db.rollback()
        if key is not None:
            existing = (
                await db.execute(
                    select(McpApprovalRequest).where(
                        McpApprovalRequest.tenant_id == tenant_id,
                        McpApprovalRequest.idempotency_key == key,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                if (
                    existing.kind != kind
                    or (existing.target or {}) != (target or {})
                    or (existing.execution_kind or None) != (execution_kind or None)
                ):
                    raise ValueError(
                        "idempotency_key was already used for a different draft."
                    )
                return existing, False
        if dedupe_hash is not None:
            existing_active = (
                await db.execute(
                    select(McpApprovalRequest).where(
                        McpApprovalRequest.tenant_id == tenant_id,
                        McpApprovalRequest.dedupe_hash == dedupe_hash,
                        McpApprovalRequest.status.in_(ACTIVE_DEDUPE_STATUSES),
                    )
                )
            ).scalar_one_or_none()
            if existing_active is not None:
                return existing_active, False
        raise


async def decide_request(
    db,
    *,
    ctx,
    request_id: str,
    decision: str,
    note: str | None = None,
    text_override: str | None = None,
):
    """Record a human approve/reject decision. Returns the updated row.

    Executable requests approved here become ``queued`` and a durable
    ``mcp-exec:<request_id>`` job is inserted in the same transaction; the
    HTTP handler returns immediately and the jobs worker executes later.
    Draft-only requests stay decision-only (``approved``/``rejected``).
    Repeating the same decision is idempotent; a conflicting decision raises
    ``ValueError``.
    """
    from .execution import enqueue_execution
    from .models import McpApprovalEvent, McpApprovalRequest

    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject.")
    query = select(McpApprovalRequest).where(
        McpApprovalRequest.id == str(request_id or ""),
        McpApprovalRequest.tenant_id == ctx.tenant_id,
    )
    bind = getattr(db, "bind", None)
    if bind is not None and getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
        query = query.with_for_update()
    row = (await db.execute(query)).scalar_one_or_none()
    if row is None:
        raise LookupError("Draft not found")
    if not can_decide(ctx, row.kind, row.target):
        raise PermissionError("Missing permission or branch access for this draft.")

    executable = row.execution_kind is not None
    desired = (
        "queued"
        if decision == "approve" and executable
        else "approved"
        if decision == "approve"
        else "rejected"
    )
    if row.status != "pending":
        if row.status == desired:
            return row
        if decision == "approve":
            if row.status == "executed":
                return row
            if executable and row.status in ("approved", "queued", "executing"):
                if row.status == "approved":
                    # Legacy approved row without a durable job: queue it now.
                    row.status = "queued"
                    row.updated_at = datetime.now(timezone.utc)
                    db.add(row)
                    await enqueue_execution(
                        db,
                        tenant_id=row.tenant_id,
                        request_id=row.id,
                        actor_user_id=getattr(ctx.user, "id", None),
                    )
                    db.add(
                        McpApprovalEvent(
                            request_id=row.id,
                            tenant_id=row.tenant_id,
                            action="queued",
                            actor_kind="system",
                            actor_id=getattr(ctx.user, "id", None),
                            note="Queued for background execution",
                        )
                    )
                    await db.commit()
                    await db.refresh(row)
                return row
        raise ValueError("This draft has already been decided.")

    now = datetime.now(timezone.utc)
    payload = decode_payload(row.payload_encrypted)
    note_text = (note or "").strip()[:1000] or None
    edited = False
    if decision == "approve" and text_override is not None:
        if row.kind not in EDITABLE_KINDS:
            raise ValueError("This draft kind cannot be edited before approval.")
        new_text = str(text_override).strip()[:8000]
        if not new_text:
            raise ValueError("Draft text cannot be empty.")
        if new_text != (payload.get("text") or ""):
            payload["text"] = new_text
            row.payload_encrypted = encode_payload(payload)
            edited = True
    row.status = desired
    row.decided_by = getattr(ctx.user, "id", None)
    row.decided_at = now
    row.decision_note = note_text
    row.updated_at = now
    if edited:
        db.add(
            McpApprovalEvent(
                request_id=row.id,
                tenant_id=row.tenant_id,
                action="edited",
                actor_kind="user",
                actor_id=getattr(ctx.user, "id", None),
                note="Draft text edited before approval",
            )
        )
    db.add(
        McpApprovalEvent(
            request_id=row.id,
            tenant_id=row.tenant_id,
            action="approved" if decision == "approve" else "rejected",
            actor_kind="user",
            actor_id=getattr(ctx.user, "id", None),
            note=note_text,
        )
    )
    if decision == "approve" and executable:
        await enqueue_execution(
            db,
            tenant_id=row.tenant_id,
            request_id=row.id,
            actor_user_id=getattr(ctx.user, "id", None),
        )
        db.add(
            McpApprovalEvent(
                request_id=row.id,
                tenant_id=row.tenant_id,
                action="queued",
                actor_kind="system",
                actor_id=getattr(ctx.user, "id", None),
                note="Queued for background execution",
            )
        )
    await db.commit()
    await db.refresh(row)
    return row


async def list_events_for(db, tenant_id: str, request_id: str, limit: int = 25):
    from .models import McpApprovalEvent

    return list(
        (
            await db.execute(
                select(McpApprovalEvent)
                .where(
                    McpApprovalEvent.tenant_id == tenant_id,
                    McpApprovalEvent.request_id == request_id,
                )
                .order_by(McpApprovalEvent.created_at.asc())
                .limit(limit)
            )
        ).scalars().all()
    )
