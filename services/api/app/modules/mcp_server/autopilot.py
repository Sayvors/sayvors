"""Workspace MCP preferences: optional per-feature Auto Pilot auto-approval.

Defaults fail closed: every executable MCP action request waits in
``mcp_approval_requests`` until a logged-in Sayvors user with the matching
permission approves it. When the workspace owner explicitly enables
``auto_approve_actions`` (Settings -> Connections "Turn on all") or selects
individual areas in ``auto_approve_features``, newly created executable
requests in those areas are approved by the workspace Auto Pilot actor and a
durable ``mcp.execute_action`` job is queued. The unified jobs worker runs
the same ``executor`` path with all domain/policy re-checks. Draft-only
Phase 2 rows keep ``execution_kind`` NULL and never execute.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS: dict = {
    "auto_approve_actions": False,
    "auto_approve_features": [],
}

# Approval-action feature areas shown as checkboxes in Settings -> Connections.
# Each credential's auto pilot can enable all areas or only selected ones.
AUTOPILOT_FEATURES: tuple[tuple[str, str], ...] = (
    ("review_replies", "Review replies"),
    ("social_replies", "Social replies & moderation"),
    ("review_requests", "Review requests"),
    ("posts_media", "Posts & media"),
    ("google_profile", "Google profile & Guard"),
    ("action_links", "Google action links"),
    ("competitor_refresh", "Competitor monitoring"),
    ("reports", "Reports"),
    ("local_rank_scans", "Local rank scans"),
    ("ai_visibility_scans", "AI visibility scans"),
)
AUTOPILOT_FEATURE_KEYS: tuple[str, ...] = tuple(key for key, _ in AUTOPILOT_FEATURES)

FEATURE_BY_KIND: dict[str, str] = {
    "review_reply_publish": "review_replies",
    "review_reply_edit": "review_replies",
    "review_reply_delete": "review_replies",
    "review_reply_batch_publish": "review_replies",
    "comment_reply_publish": "social_replies",
    "comment_moderation": "social_replies",
    "mention_reply_publish": "social_replies",
    "dm_reply_publish": "social_replies",
    "review_request_send": "review_requests",
    "post_publish": "posts_media",
    "google_post_update": "posts_media",
    "google_post_delete": "posts_media",
    "google_media_add": "posts_media",
    "google_media_delete": "posts_media",
    "hours_update": "google_profile",
    "location_details_update": "google_profile",
    "services_update": "google_profile",
    "guard_restore": "google_profile",
    "google_open_override": "google_profile",
    "google_action_link_create": "action_links",
    "google_action_link_update": "action_links",
    "google_action_link_delete": "action_links",
    "competitor_refresh": "competitor_refresh",
    "report_generate": "reports",
    "local_rank_scan": "local_rank_scans",
    "ai_visibility_scan": "ai_visibility_scans",
}


def normalize_feature_list(raw) -> list[str]:
    """Validate and order a list of autopilot feature keys."""
    if not isinstance(raw, (list, tuple, set)):
        return []
    requested = {str(item).strip() for item in raw if str(item).strip()}
    unknown = sorted(requested - set(AUTOPILOT_FEATURE_KEYS))
    if unknown:
        raise ValueError(
            "Unknown MCP autopilot feature(s): " + ", ".join(unknown)
        )
    return [key for key in AUTOPILOT_FEATURE_KEYS if key in requested]


def normalize_settings(raw) -> dict:
    source = raw if isinstance(raw, dict) else {}
    all_enabled = source.get("auto_approve_actions") is True
    raw_features = source.get("auto_approve_features")
    if all_enabled:
        features = list(AUTOPILOT_FEATURE_KEYS)
    else:
        try:
            features = normalize_feature_list(raw_features)
        except ValueError:
            # Stored rows may predate a removed feature; keep only known keys.
            features = [
                key
                for key in AUTOPILOT_FEATURE_KEYS
                if isinstance(raw_features, (list, tuple, set))
                and key in raw_features
            ]
    return {
        "auto_approve_actions": bool(features)
        and len(features) == len(AUTOPILOT_FEATURE_KEYS),
        "auto_approve_features": features,
    }


async def get_settings(db, tenant_id: str) -> dict:
    """Read the workspace owner's MCP settings; missing row -> safe defaults."""
    from ..users.models import User

    owner = (
        await db.execute(
            select(User).where(User.id == str(tenant_id))
        )
    ).scalar_one_or_none()
    if owner is None:
        return normalize_settings(None)
    return normalize_settings(owner.mcp_settings)


async def set_settings(
    db,
    tenant_id: str,
    *,
    auto_approve_actions: bool = False,
    auto_approve_features: list[str] | None = None,
) -> dict:
    """Persist per-feature Auto Pilot toggles on the workspace owner row.

    ``auto_approve_actions=True`` is the legacy "allow everything" shortcut;
    when omitted, callers can send an explicit feature list.
    """
    from ..users.models import User

    if auto_approve_actions:
        features = list(AUTOPILOT_FEATURE_KEYS)
    elif auto_approve_features is not None:
        features = normalize_feature_list(auto_approve_features)
    else:
        features = []
    owner = (
        await db.execute(
            select(User).where(User.id == str(tenant_id))
        )
    ).scalar_one_or_none()
    if owner is None:
        raise LookupError("Workspace owner not found")
    data = normalize_settings(
        {
            "auto_approve_actions": len(features) == len(AUTOPILOT_FEATURE_KEYS),
            "auto_approve_features": features,
        }
    )
    owner.mcp_settings = data
    await db.commit()
    return dict(data)


async def auto_approve_enabled(
    db, tenant_id: str, kind: str | None = None
) -> bool:
    """Whether Auto Pilot may auto-approve this kind (or every kind)."""
    data = await get_settings(db, tenant_id)
    if kind is None:
        return bool(data.get("auto_approve_actions"))
    if data.get("auto_approve_actions"):
        return True
    feature = FEATURE_BY_KIND.get(kind)
    if feature is None:
        return False
    return feature in (data.get("auto_approve_features") or [])


async def auto_approve_and_execute(db, *, tenant_id: str, request_id: str):
    """Approve one pending executable request as Auto Pilot and queue its job.

    Returns the resulting row (``queued``) or None if the workspace owner
    cannot be resolved (fail closed: request stays pending). Execution runs on
    the unified jobs worker with the same policy gates as a human approval;
    the MCP tool call returns immediately instead of holding the request open.
    """
    from ..users.models import User
    from .execution import enqueue_execution
    from .models import McpApprovalEvent, McpApprovalRequest

    owner = (
        await db.execute(
            select(User).where(User.id == str(tenant_id))
        )
    ).scalar_one_or_none()
    if owner is None:
        logger.warning(
            "MCP Auto Pilot skipped: workspace owner missing for tenant=%s request=%s",
            tenant_id,
            request_id,
        )
        return None
    row = (
        await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.id == str(request_id),
                McpApprovalRequest.tenant_id == str(tenant_id),
            )
        )
    ).scalar_one_or_none()
    if (
        row is None
        or row.status != "pending"
        or row.execution_kind is None
    ):
        return row
    now = datetime.now(timezone.utc)
    row.status = "queued"
    row.decided_by = None
    row.decided_at = now
    row.decision_note = "Auto-approved by workspace MCP Auto Pilot"
    row.updated_at = now
    db.add(
        McpApprovalEvent(
            request_id=row.id,
            tenant_id=row.tenant_id,
            action="auto_approved",
            actor_kind="autopilot",
            actor_id=owner.id,
            note="Workspace MCP Auto Pilot",
        )
    )
    await enqueue_execution(
        db,
        tenant_id=row.tenant_id,
        request_id=row.id,
        actor_user_id=owner.id,
    )
    db.add(
        McpApprovalEvent(
            request_id=row.id,
            tenant_id=row.tenant_id,
            action="queued",
            actor_kind="system",
            actor_id=owner.id,
            note="Queued for background execution",
        )
    )
    await db.commit()
    await db.refresh(row)
    return row
