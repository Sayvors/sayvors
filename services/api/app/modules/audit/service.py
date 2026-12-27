"""Audit webhook verification, lead persistence, notification and admin reads."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditRequest
from .schema import AuditWebhookIn

logger = logging.getLogger(__name__)

EVENT_AUDIT_REQUESTED = "audit.requested"
MAX_BODY_BYTES = 64 * 1024
SIGNATURE_SKEW_SECONDS = 300
MAX_DELIVERY_ID_LENGTH = 128
MAX_LIST_LIMIT = 100


class WebhookAuthError(ValueError):
    """Missing/invalid webhook signature or stale timestamp."""


class WebhookNotConfiguredError(ValueError):
    """The webhook shared secret has not been configured (fail closed)."""


class AuditValidationError(ValueError):
    """The webhook body failed validation after signature verification."""


def verify_signature(
    *,
    secret: str,
    timestamp: str | None,
    signature: str | None,
    raw_body: bytes,
    now: float | None = None,
) -> None:
    """Verify the Sayvors audit webhook signature over raw bytes.

    Signature is HMAC-SHA256 over ``f"{timestamp}."`` + raw request body
    (bytes, never re-stringified JSON), header ``X-Sayvors-Signature:
    sha256=<hex>``. The timestamp must be within ±5 minutes to stop replay.
    The shared secret is required (fail closed): an empty secret or a missing/
    mismatched signature is rejected, never treated as trusted.
    """
    configured = str(secret or "").strip()
    if not configured:
        raise WebhookNotConfiguredError("Audit webhook secret is not configured.")
    ts_raw = str(timestamp or "").strip()
    if not ts_raw:
        raise WebhookAuthError("Missing X-Sayvors-Timestamp header.")
    try:
        ts = int(ts_raw)
    except ValueError:
        raise WebhookAuthError("Invalid X-Sayvors-Timestamp header.") from None
    current = int(time.time() if now is None else now)
    if abs(current - ts) > SIGNATURE_SKEW_SECONDS:
        raise WebhookAuthError("Stale webhook timestamp.")
    provided = str(signature or "").strip()
    if not provided.startswith("sha256="):
        raise WebhookAuthError("Missing or invalid X-Sayvors-Signature header.")
    expected = "sha256=" + hmac.new(
        configured.encode("utf-8"),
        ts_raw.encode("utf-8") + b"." + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, provided):
        raise WebhookAuthError("Invalid webhook signature.")


def normalize_mobile(raw: Any) -> str:
    """Normalize a mobile number to E.164; default region is Saudi Arabia."""
    value = str(raw or "").strip()
    if not value:
        raise AuditValidationError("contact.mobile is required.")
    try:
        import phonenumbers

        parsed = phonenumbers.parse(value, "SA")
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.E164
            )
    except Exception:  # noqa: BLE001 - fallback below handles malformed input
        pass
    digits = re.sub(r"\D", "", value)
    if value.startswith("+"):
        candidate = "+" + digits
    elif digits.startswith("00"):
        candidate = "+" + digits[2:]
    elif digits.startswith("0") and len(digits) >= 9:
        candidate = "+966" + digits[1:]
    else:
        candidate = "+" + digits if digits else ""
    if not (8 <= len(re.sub(r"\D", "", candidate)) <= 15):
        raise AuditValidationError("contact.mobile is not a valid mobile number.")
    return candidate


def _clean_text(value: Any, limit: int) -> str | None:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit] if text else None


def prepare_payload(payload: dict[str, Any], *, header_event: str | None = None) -> dict[str, Any]:
    """Validate + normalize a parsed webhook body into column values."""
    if not isinstance(payload, dict):
        raise AuditValidationError("Invalid payload.")
    try:
        parsed = AuditWebhookIn.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(p) for p in first.get("loc") or ()) or "body"
        raise AuditValidationError(f"{loc}: {first.get('msg', 'invalid value')}") from None
    event = str(parsed.event or "").strip()
    if event != EVENT_AUDIT_REQUESTED:
        raise AuditValidationError("Unsupported audit event.")
    if header_event and str(header_event).strip() != event:
        raise AuditValidationError("X-Sayvors-Event does not match body.event.")
    contact = parsed.contact
    name = _clean_text(contact.name, 120)
    if not name or len(name) < 2:
        raise AuditValidationError("contact.name must be 2-120 characters.")
    from ..email.outbox import normalize_email

    email = normalize_email(contact.email)
    if not email:
        raise AuditValidationError("contact.email is invalid.")
    mobile = normalize_mobile(contact.mobile)
    locale = str(contact.locale or "en").strip().lower()[:8]
    if locale not in ("en", "ar"):
        raise AuditValidationError("contact.locale must be 'en' or 'ar'.")
    business = parsed.business
    no_business_yet = bool(business.no_business_yet)
    place_id = _clean_text(business.place_id, 255)
    if no_business_yet:
        place_id = None
    gmaps_link = _clean_text(business.gmaps_link, 1000)
    if gmaps_link and not gmaps_link.startswith(("https://", "http://")):
        raise AuditValidationError("business.gmaps_link must be an http(s) URL.")
    source = parsed.source
    received_at = parsed.received_at
    if received_at is not None and received_at.tzinfo is None:
        received_at = received_at.replace(tzinfo=timezone.utc)
    return {
        "event": event,
        "received_at": received_at,
        "name": name,
        "email": email,
        "mobile": mobile,
        "locale": locale,
        "place_id": place_id,
        "no_business_yet": no_business_yet,
        "gmaps_link": gmaps_link,
        "source_page": _clean_text(source.page, 500),
        "source_user_agent": _clean_text(source.user_agent, 500),
        "source_ip": _clean_text(source.ip, 64),
        "raw_payload": parsed.as_raw(),
    }


async def _find_existing_lead(
    db: AsyncSession, *, delivery: str | None, email: str
) -> tuple[AuditRequest | None, str | None]:
    """Return (existing row, dedupe reason).

    X-Sayvors-Delivery is the retry/idempotency key: the same delivery UUID
    always resolves to the same row. Email is the lead key: a re-submit with
    the same email (even via a new delivery id) resolves to the existing lead
    instead of creating a second one.
    """
    if delivery:
        existing = (
            await db.execute(
                select(AuditRequest)
                .where(AuditRequest.delivery_id == delivery)
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, "delivery"
    existing = (
        await db.execute(
            select(AuditRequest).where(AuditRequest.email == email).limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, "email"
    return None, None


async def store_audit_request(
    db: AsyncSession,
    *,
    delivery_id: str | None,
    payload: dict[str, Any],
    header_event: str | None = None,
) -> tuple[AuditRequest, bool, str | None]:
    """Idempotent lead insert. Returns (row, created, dedupe_reason)."""
    values = prepare_payload(payload, header_event=header_event)
    delivery = _clean_text(delivery_id, MAX_DELIVERY_ID_LENGTH)
    email = values["email"]
    existing, reason = await _find_existing_lead(
        db, delivery=delivery, email=email
    )
    if existing is not None:
        return existing, False, reason
    row = AuditRequest(
        id=str(uuid.uuid4()),
        delivery_id=delivery,
        status="received",
        **values,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing, reason = await _find_existing_lead(
            db, delivery=delivery, email=email
        )
        if existing is not None:
            return existing, False, reason
        raise
    await db.refresh(row)
    return row, True, None


async def notify_admin_new_audit_request(db: AsyncSession, row: AuditRequest) -> None:
    """Best-effort admin bell notification; must never fail the webhook ack."""
    try:
        from ..admin.service import create_admin_notification

        bits = [
            row.email,
            row.mobile,
            f"locale={row.locale}",
        ]
        if row.no_business_yet:
            bits.append("no Google Business Profile yet")
        elif row.place_id:
            bits.append(f"place_id={row.place_id}")
        elif row.gmaps_link:
            bits.append("Google Maps link provided")
        if row.source_page:
            bits.append(f"page={row.source_page}")
        await create_admin_notification(
            db,
            kind="audit_request",
            severity="info",
            title=f"New audit request: {row.name}"[:200],
            body=" · ".join(bits)[:1000],
            href="/audit-requests",
        )
    except Exception as exc:  # noqa: BLE001 - lead is already saved
        logger.warning(
            "Admin notification for audit request %s failed: %s",
            row.id,
            type(exc).__name__,
        )
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def serialize_audit_request(row: AuditRequest) -> dict[str, Any]:
    report = row.audit_report if isinstance(row.audit_report, dict) else {}
    business = report.get("business") if isinstance(report.get("business"), dict) else {}
    return {
        "id": row.id,
        "delivery_id": row.delivery_id,
        "event": row.event,
        "name": row.name,
        "email": row.email,
        "mobile": row.mobile,
        "locale": row.locale,
        "place_id": row.place_id,
        "business_name": business.get("name") if business else None,
        "no_business_yet": bool(row.no_business_yet),
        "gmaps_link": row.gmaps_link,
        "source_page": row.source_page,
        "source_user_agent": row.source_user_agent,
        "source_ip": row.source_ip,
        "status": row.status,
        "received_at": _iso(row.received_at),
        "created_at": _iso(row.created_at),
        "attempts": int(row.attempts or 0),
        "next_attempt_at": _iso(row.next_attempt_at),
        "started_at": _iso(row.started_at),
        "completed_at": _iso(row.completed_at),
        "last_error": row.last_error,
        "report_generated_at": _iso(row.report_generated_at),
        "emailed_at": _iso(row.emailed_at),
        "email_status": row.email_status or "pending",
        "email_error": row.email_error,
        "has_report": bool(row.report_pdf_key),
        "score": report.get("score"),
        "grade": report.get("grade"),
        "report_source": report.get("source"),
        "pdf_renderer": report.get("pdf_renderer"),
    }


async def reset_audit_request(db: AsyncSession, lead_id: str) -> AuditRequest | None:
    """Admin action: queue a lead for a fresh audit run by the worker."""
    row = await db.get(AuditRequest, str(lead_id))
    if row is None:
        return None
    now = datetime.now(timezone.utc)
    row.status = "received"
    row.attempts = 0
    row.next_attempt_at = now
    row.claimed_at = None
    row.claimed_by = None
    row.started_at = None
    row.completed_at = None
    row.last_error = None
    row.email_status = "pending"
    row.email_error = None
    row.emailed_at = None
    row.updated_at = now
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def resend_audit_report(
    db: AsyncSession, lead_id: str, *, now: datetime | None = None
) -> tuple[AuditRequest | None, bool]:
    """Admin action: re-queue the existing PDF report email."""
    row = await db.get(AuditRequest, str(lead_id))
    if row is None:
        return None, False
    if not row.report_pdf_key:
        raise ValueError("Audit report has not been generated yet. Run the audit first.")
    from .worker import enqueue_audit_report_email

    outbox_id = await enqueue_audit_report_email(db, row, now=now, resend=True)
    fresh = await db.get(AuditRequest, str(lead_id))
    return fresh, bool(outbox_id)


async def get_audit_report_pdf(
    db: AsyncSession, lead_id: str
) -> tuple[bytes, str] | None:
    """Return (pdf bytes, filename) for an operator download."""
    row = await db.get(AuditRequest, str(lead_id))
    if row is None:
        return None
    if not row.report_pdf_key:
        raise ValueError("Audit report has not been generated yet.")
    from ...core.storage import get_doc
    from .worker import AUDIT_BUCKET, _safe_filename

    data = await asyncio.to_thread(get_doc, AUDIT_BUCKET, row.report_pdf_key)
    report = row.audit_report if isinstance(row.audit_report, dict) else {}
    return data, _safe_filename(row, report)


async def list_audit_requests(
    db: AsyncSession,
    *,
    limit: int = 50,
    offset: int = 0,
    q: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(MAX_LIST_LIMIT, int(limit or 50)))
    offset = max(0, int(offset or 0))
    base = select(AuditRequest)
    if q and str(q).strip():
        pattern = f"%{str(q).strip()[:200]}%"
        base = base.where(
            or_(
                AuditRequest.name.ilike(pattern),
                AuditRequest.email.ilike(pattern),
                AuditRequest.mobile.ilike(pattern),
                AuditRequest.place_id.ilike(pattern),
            )
        )
    if status and str(status).strip():
        base = base.where(AuditRequest.status == str(status).strip()[:24])
    total = int(
        (
            await db.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        or 0
    )
    rows = list(
        (
            await db.execute(
                base.order_by(AuditRequest.created_at.desc(), AuditRequest.id.desc())
                .limit(limit)
                .offset(offset)
            )
        ).scalars().all()
    )
    return {
        "items": [serialize_audit_request(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
