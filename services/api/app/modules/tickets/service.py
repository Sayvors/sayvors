"""Ticket lifecycle: idempotent opening, branch-scoped queue, SLA maths.

Scoped like every tenant module: callers pass the tenant id resolved from the
authenticated context, and the branch restriction comes from the caller's
team context (``visible_channel_ids``), never from a request parameter.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..channels.service import decrypt_message_content, encrypt_message_content
from .models import Ticket

logger = logging.getLogger(__name__)

SOURCES = {"review", "comment", "mention", "dm", "survey", "manual"}
SEVERITIES = ("critical", "high", "medium", "low")
STATUSES = ("open", "acknowledged", "resolved", "dismissed")
OPEN_STATUSES = ("open", "acknowledged")

# Response targets by severity. Named constants: these are promises to the
# customer, so changing one is a product decision, not a tweak.
SEVERITY_SLA_MINUTES = {
    "critical": 60,
    "high": 4 * 60,
    "medium": 24 * 60,
    "low": 3 * 24 * 60,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def sla_due(severity: str, now: datetime | None = None) -> datetime:
    minutes = SEVERITY_SLA_MINUTES.get(severity, SEVERITY_SLA_MINUTES["medium"])
    return (now or _now()) + timedelta(minutes=minutes)


async def open_ticket(
    db: AsyncSession,
    tenant_id: str,
    *,
    source: str,
    source_ref: str,
    subject: str,
    body: str,
    severity: str = "medium",
    channel_id: str | None = None,
) -> Ticket | None:
    """Open one ticket for a source row; None when it already exists.

    Idempotent under concurrency: the unique (tenant, source, ref) index is
    the arbiter, the pre-check only avoids an expected IntegrityError.
    """
    if source not in SOURCES:
        raise ValueError(f"Unknown ticket source: {source}")
    if severity not in SEVERITIES:
        severity = "medium"
    ref = str(source_ref)[:200]
    if not ref:
        raise ValueError("A ticket needs a source reference")
    existing = (
        await db.execute(
            select(Ticket.id).where(
                Ticket.tenant_id == tenant_id,
                Ticket.source == source,
                Ticket.source_ref == ref,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return None
    row = Ticket(
        tenant_id=tenant_id,
        channel_id=channel_id,
        source=source,
        source_ref=ref,
        subject=(subject or "")[:300],
        body=encrypt_message_content(body or "") or "",
        severity=severity,
        sla_minutes=SEVERITY_SLA_MINUTES.get(severity, SEVERITY_SLA_MINUTES["medium"]),
        sla_due_at=sla_due(severity),
        status="open",
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        return None
    return row


def serialize(row: Ticket) -> dict:
    """API shape; decrypts the body and derives the SLA state."""
    now = _now()
    due = _as_aware(row.sla_due_at)
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "channel_id": row.channel_id,
        "source": row.source,
        "source_ref": row.source_ref,
        "subject": row.subject,
        "body": decrypt_message_content(row.body),
        "severity": row.severity,
        "status": row.status,
        "sla_minutes": row.sla_minutes,
        "sla_due_at": row.sla_due_at.isoformat() if row.sla_due_at else None,
        "overdue": bool(
            row.status in OPEN_STATUSES and due is not None and due < now
        ),
        "first_response_at": row.first_response_at.isoformat() if row.first_response_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
        "assigned_to": row.assigned_to,
        "resolution_note": row.resolution_note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_tickets(
    db: AsyncSession,
    tenant_id: str,
    *,
    status: str | None = None,
    severity: str | None = None,
    channel_id: str | None = None,
    visible_channel_ids: set[str] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Ticket], int]:
    where = [Ticket.tenant_id == tenant_id]
    if status == "open":
        where.append(Ticket.status.in_(OPEN_STATUSES))
    elif status:
        where.append(Ticket.status == status)
    if severity:
        where.append(Ticket.severity == severity)
    if channel_id:
        where.append(Ticket.channel_id == channel_id)
    if visible_channel_ids is not None:
        # A branch manager sees only their branches (and channel-less rows
        # never, since they cannot be attributed to one).
        where.append(Ticket.channel_id.in_(visible_channel_ids))
    total = (
        await db.execute(select(func.count()).select_from(Ticket).where(*where))
    ).scalar_one()
    rows = (
        await db.execute(
            select(Ticket)
            .where(*where)
            # Overdue first, then the nearest deadline, then newest.
            .order_by(Ticket.sla_due_at.asc(), Ticket.created_at.desc())
            .limit(max(1, min(limit, 200)))
            .offset(max(0, offset))
        )
    ).scalars().all()
    return list(rows), int(total)


async def get_ticket(
    db: AsyncSession, tenant_id: str, ticket_id: str
) -> Ticket | None:
    return (
        await db.execute(
            select(Ticket).where(Ticket.id == ticket_id, Ticket.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()


async def update_ticket(
    db: AsyncSession,
    row: Ticket,
    *,
    status: str | None = None,
    assigned_to: str | None = None,
    resolution_note: str | None = None,
    clear_assignee: bool = False,
) -> Ticket:
    if status is not None:
        if status not in STATUSES:
            raise ValueError(f"Unknown ticket status: {status}")
        row.status = status
        if status == "acknowledged" and row.first_response_at is None:
            row.first_response_at = _now()
        elif status in ("resolved", "dismissed"):
            row.resolved_at = _now()
            if row.first_response_at is None:
                row.first_response_at = _now()
        elif status in OPEN_STATUSES:
            row.resolved_at = None
    if clear_assignee:
        row.assigned_to = None
    elif assigned_to is not None:
        row.assigned_to = assigned_to or None
    if resolution_note is not None:
        row.resolution_note = resolution_note[:2000] or None
    await db.commit()
    await db.refresh(row)
    return row


async def stats(
    db: AsyncSession,
    tenant_id: str,
    *,
    visible_channel_ids: set[str] | None = None,
) -> dict:
    """Queue health: open, overdue, by severity, average first response."""
    now = _now()
    where = [Ticket.tenant_id == tenant_id]
    if visible_channel_ids is not None:
        where.append(Ticket.channel_id.in_(visible_channel_ids))
    by_severity = dict(
        (
            await db.execute(
                select(Ticket.severity, func.count())
                .where(*where, Ticket.status.in_(OPEN_STATUSES))
                .group_by(Ticket.severity)
            )
        ).all()
    )
    open_count = int(sum(by_severity.values()))
    overdue = (
        await db.execute(
            select(func.count())
            .select_from(Ticket)
            .where(
                *where, Ticket.status.in_(OPEN_STATUSES), Ticket.sla_due_at < now
            )
        )
    ).scalar_one()
    resolved_today = (
        await db.execute(
            select(func.count())
            .select_from(Ticket)
            .where(
                *where,
                Ticket.resolved_at >= now.replace(hour=0, minute=0, second=0, microsecond=0),
            )
        )
    ).scalar_one()
    # Tests run on SQLite, production on PostgreSQL. julianday() is SQLite-only
    # and extract(epoch ...) is PostgreSQL-only, so pick the expression by
    # dialect; both return the response time in seconds before averaging.
    dialect = db.bind.dialect.name if db.bind is not None else "postgresql"
    if dialect == "postgresql":
        response_seconds = func.extract(
            "epoch", Ticket.first_response_at - Ticket.created_at
        )
    else:
        response_seconds = (
            func.julianday(Ticket.first_response_at)
            - func.julianday(Ticket.created_at)
        ) * 86_400
    avg_minutes = (
        await db.execute(
            select(func.avg(response_seconds) / 60).where(
                *where, Ticket.first_response_at.isnot(None)
            )
        )
    ).scalar_one()
    return {
        "open": open_count,
        "overdue": int(overdue or 0),
        "resolved_today": int(resolved_today or 0),
        "by_severity": {s: int(by_severity.get(s, 0)) for s in SEVERITIES},
        "avg_first_response_minutes": round(float(avg_minutes), 1) if avg_minutes is not None else None,
    }
