"""MCP usage aggregation for Settings -> Connections and platform admin.

Every MCP tool call is already written to ``mcp_tool_calls`` (redacted args,
tenant + credential + status + duration). These read models aggregate that
audit trail in bounded windows so a workspace can see which connection and
which tool drives calls, failures and latency without scanning unbounded rows.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .constants import parse_scope_string
from .models import (
    McpOAuthClient,
    McpOAuthConnection,
    McpToken,
    McpToolCall,
)

MAX_USAGE_DAYS = 90
MAX_CREDENTIAL_ROWS = 100
MAX_TOOL_ROWS = 10
MAX_RECENT_ERRORS = 10


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _usage_columns():
    return (
        func.count(McpToolCall.id),
        func.coalesce(
            func.sum(case((McpToolCall.status == "ok", 1), else_=0)), 0
        ),
        func.coalesce(
            func.sum(case((McpToolCall.status == "denied", 1), else_=0)), 0
        ),
        func.coalesce(
            func.sum(case((McpToolCall.status == "error", 1), else_=0)), 0
        ),
        func.coalesce(func.avg(McpToolCall.duration_ms), 0.0),
        func.max(McpToolCall.created_at),
    )


def _usage_dict(row) -> dict[str, Any]:
    calls, ok, denied, errors, avg_ms, last_at = row
    return {
        "calls": int(calls or 0),
        "ok": int(ok or 0),
        "denied": int(denied or 0),
        "errors": int(errors or 0),
        "avg_duration_ms": round(float(avg_ms or 0.0), 1),
        "last_call_at": _iso(last_at),
    }


def _zero_usage() -> dict[str, Any]:
    return {
        "calls": 0,
        "ok": 0,
        "denied": 0,
        "errors": 0,
        "avg_duration_ms": 0.0,
        "last_call_at": None,
    }


async def tenant_usage(
    db: AsyncSession, tenant_id: str, *, days: int = 30
) -> dict[str, Any]:
    """Aggregate audit rows for one tenant over a bounded window."""
    days = max(1, min(int(days or 30), MAX_USAGE_DAYS))
    since = datetime.now(UTC) - timedelta(days=days)
    where = (
        McpToolCall.tenant_id == tenant_id,
        McpToolCall.created_at >= since,
    )

    totals_row = (
        await db.execute(
            select(
                *_usage_columns(),
            ).where(*where)
        )
    ).one()
    summary = _usage_dict(totals_row)

    grouped_rows = (
        await db.execute(
            select(
                McpToolCall.credential_kind,
                McpToolCall.credential_id,
                *_usage_columns(),
            )
            .where(*where)
            .group_by(McpToolCall.credential_kind, McpToolCall.credential_id)
            .limit(200)
        )
    ).all()
    by_key: dict[tuple[str, str | None], dict[str, Any]] = {}
    for row in grouped_rows:
        kind = str(row[0] or "direct")
        cred_id = str(row[1]) if row[1] is not None else None
        by_key[(kind, cred_id)] = _usage_dict(row[2:])

    tokens = list(
        (
            await db.execute(
                select(McpToken)
                .where(McpToken.tenant_id == tenant_id)
                .order_by(McpToken.created_at.desc())
                .limit(MAX_CREDENTIAL_ROWS)
            )
        ).scalars().all()
    )
    connections = list(
        (
            await db.execute(
                select(McpOAuthConnection, McpOAuthClient.client_name)
                .outerjoin(
                    McpOAuthClient,
                    McpOAuthClient.client_id == McpOAuthConnection.client_id,
                )
                .where(McpOAuthConnection.tenant_id == tenant_id)
                .order_by(McpOAuthConnection.created_at.desc())
                .limit(MAX_CREDENTIAL_ROWS)
            )
        ).all()
    )

    credentials: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str | None]] = set()
    for token in tokens:
        key = ("pat", token.id)
        seen_keys.add(key)
        credentials.append(
            {
                "kind": "pat",
                "credential_id": token.id,
                "label": token.name,
                "prefix": token.prefix,
                "scopes": list(parse_scope_string(token.scopes)),
                "status": "revoked" if token.revoked_at else "active",
                "created_at": _iso(token.created_at),
                "last_used_at": _iso(token.last_used_at),
                **by_key.get(key, _zero_usage()),
            }
        )
    for connection, client_name in connections:
        key = ("oauth", connection.id)
        seen_keys.add(key)
        credentials.append(
            {
                "kind": "oauth",
                "credential_id": connection.id,
                "label": client_name or connection.client_id,
                "prefix": None,
                "scopes": list(parse_scope_string(connection.scopes)),
                "status": "revoked" if connection.revoked_at else "active",
                "created_at": _iso(connection.created_at),
                "last_used_at": _iso(connection.last_used_at),
                **by_key.get(key, _zero_usage()),
            }
        )
    for (kind, cred_id), usage in by_key.items():
        if (kind, cred_id) in seen_keys:
            continue
        if kind == "direct" and cred_id is None:
            label = "In-process / direct"
            prefix = None
        else:
            label = "Removed credential" if cred_id else "Unknown credential"
            prefix = cred_id[:12] if cred_id else None
        credentials.append(
            {
                "kind": kind,
                "credential_id": cred_id,
                "label": label,
                "prefix": prefix,
                "scopes": [],
                "status": "unknown",
                "created_at": None,
                "last_used_at": None,
                **usage,
            }
        )
    credentials.sort(
        key=lambda item: (-int(item.get("calls") or 0), str(item.get("label") or ""))
    )
    credentials = credentials[:MAX_CREDENTIAL_ROWS]

    tool_rows = (
        await db.execute(
            select(
                McpToolCall.tool_name,
                func.count(McpToolCall.id),
                func.coalesce(
                    func.sum(case((McpToolCall.status == "ok", 1), else_=0)), 0
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (McpToolCall.status.in_(("denied", "error")), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(func.avg(McpToolCall.duration_ms), 0.0),
            )
            .where(*where)
            .group_by(McpToolCall.tool_name)
            .order_by(func.count(McpToolCall.id).desc())
            .limit(MAX_TOOL_ROWS)
        )
    ).all()
    by_tool = [
        {
            "tool_name": row[0],
            "calls": int(row[1] or 0),
            "ok": int(row[2] or 0),
            "failed": int(row[3] or 0),
            "avg_duration_ms": round(float(row[4] or 0.0), 1),
        }
        for row in tool_rows
    ]

    error_rows = list(
        (
            await db.execute(
                select(McpToolCall)
                .where(*where, McpToolCall.status != "ok")
                .order_by(McpToolCall.created_at.desc())
                .limit(MAX_RECENT_ERRORS)
            )
        ).scalars().all()
    )
    recent_errors = [
        {
            "created_at": _iso(row.created_at),
            "tool_name": row.tool_name,
            "status": row.status,
            "error_code": row.error_code,
            "duration_ms": int(row.duration_ms or 0),
            "credential_kind": row.credential_kind,
            "credential_id": row.credential_id,
        }
        for row in error_rows
    ]
    return {
        "window_days": days,
        "since": since.isoformat(),
        "summary": summary,
        "credentials": credentials,
        "by_tool": by_tool,
        "recent_errors": recent_errors,
    }


async def platform_usage(
    db: AsyncSession,
    *,
    days: int = 30,
    tenant_limit: int = 50,
) -> dict[str, Any]:
    """Admin platform-wide MCP activity: totals, top tenants, tools and errors."""
    from ..users.models import User

    days = max(1, min(int(days or 30), MAX_USAGE_DAYS))
    tenant_limit = max(1, min(int(tenant_limit or 50), 200))
    since = datetime.now(UTC) - timedelta(days=days)
    where = (McpToolCall.created_at >= since,)

    totals = _usage_dict(
        (await db.execute(select(*_usage_columns()).where(*where))).one()
    )
    tenant_rows = (
        await db.execute(
            select(
                McpToolCall.tenant_id,
                User.email,
                func.count(McpToolCall.id),
                func.coalesce(
                    func.sum(case((McpToolCall.status == "ok", 1), else_=0)), 0
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (McpToolCall.status.in_(("denied", "error")), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.max(McpToolCall.created_at),
            )
            .outerjoin(User, User.id == McpToolCall.tenant_id)
            .where(*where)
            .group_by(McpToolCall.tenant_id, User.email)
            .order_by(func.count(McpToolCall.id).desc())
            .limit(tenant_limit)
        )
    ).all()
    by_tenant = [
        {
            "tenant_id": row[0],
            "email": row[1],
            "calls": int(row[2] or 0),
            "ok": int(row[3] or 0),
            "failed": int(row[4] or 0),
            "last_call_at": _iso(row[5]),
        }
        for row in tenant_rows
    ]
    tool_rows = (
        await db.execute(
            select(
                McpToolCall.tool_name,
                func.count(McpToolCall.id),
                func.coalesce(
                    func.sum(
                        case(
                            (McpToolCall.status.in_(("denied", "error")), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(func.avg(McpToolCall.duration_ms), 0.0),
            )
            .where(*where)
            .group_by(McpToolCall.tool_name)
            .order_by(func.count(McpToolCall.id).desc())
            .limit(MAX_TOOL_ROWS)
        )
    ).all()
    cred_rows = (
        await db.execute(
            select(
                McpToolCall.tenant_id,
                McpToolCall.credential_kind,
                McpToolCall.credential_id,
                func.count(McpToolCall.id),
                func.coalesce(
                    func.sum(
                        case(
                            (McpToolCall.status.in_(("denied", "error")), 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.max(McpToolCall.created_at),
            )
            .where(*where)
            .group_by(
                McpToolCall.tenant_id,
                McpToolCall.credential_kind,
                McpToolCall.credential_id,
            )
            .order_by(func.count(McpToolCall.id).desc())
            .limit(50)
        )
    ).all()
    tenant_ids = {row[0] for row in cred_rows}
    emails: dict[str, str | None] = {}
    if tenant_ids:
        email_rows = (
            await db.execute(
                select(User.id, User.email).where(User.id.in_(tenant_ids))
            )
        ).all()
        emails = {str(row[0]): row[1] for row in email_rows}
    pat_ids = {
        str(row[2])
        for row in cred_rows
        if row[1] == "pat" and row[2]
    }
    oauth_ids = {
        str(row[2])
        for row in cred_rows
        if row[1] == "oauth" and row[2]
    }
    pat_labels: dict[str, tuple[str, str]] = {}
    if pat_ids:
        for token in (
            await db.execute(
                select(McpToken).where(McpToken.id.in_(pat_ids))
            )
        ).scalars().all():
            pat_labels[token.id] = (token.name, token.prefix)
    oauth_labels: dict[str, str] = {}
    if oauth_ids:
        for connection, client_name in (
            await db.execute(
                select(McpOAuthConnection, McpOAuthClient.client_name)
                .outerjoin(
                    McpOAuthClient,
                    McpOAuthClient.client_id == McpOAuthConnection.client_id,
                )
                .where(McpOAuthConnection.id.in_(oauth_ids))
            )
        ).all():
            oauth_labels[connection.id] = client_name or connection.client_id
    by_credential = []
    for row in cred_rows:
        tenant_id = str(row[0])
        kind = str(row[1] or "direct")
        cred_id = str(row[2]) if row[2] is not None else None
        if kind == "pat" and cred_id in pat_labels:
            label, prefix = pat_labels[cred_id]
        elif kind == "oauth" and cred_id in oauth_labels:
            label, prefix = oauth_labels[cred_id], None
        elif kind == "direct" and cred_id is None:
            label, prefix = "In-process / direct", None
        else:
            label, prefix = "Unknown credential", (cred_id or "")[:12] or None
        by_credential.append(
            {
                "tenant_id": tenant_id,
                "email": emails.get(tenant_id),
                "kind": kind,
                "credential_id": cred_id,
                "label": label,
                "prefix": prefix,
                "calls": int(row[3] or 0),
                "failed": int(row[4] or 0),
                "last_call_at": _iso(row[5]),
            }
        )
    return {
        "window_days": days,
        "since": since.isoformat(),
        "summary": totals,
        "by_tenant": by_tenant,
        "by_credential": by_credential,
        "by_tool": [
            {
                "tool_name": row[0],
                "calls": int(row[1] or 0),
                "failed": int(row[2] or 0),
                "avg_duration_ms": round(float(row[3] or 0.0), 1),
            }
            for row in tool_rows
        ],
    }
