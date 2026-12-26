"""Background audit worker: claim leads, audit, render PDF, email report.

Safe across multiple replicas: candidates are claimed with an optimistic
conditional UPDATE on ``(id, status, attempts)`` so only one replica can win a
given row; stale ``auditing`` leases expire and become reclaimable. Each lead
runs in its own DB session, bounded batch/concurrency/attempts, and every
failure is recorded with backoff instead of lost.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import re
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.storage import get_doc, put_doc
from ...database import async_session
from ..email import templates as email_templates
from ..email.outbox import enqueue_email
from .collect import AuditConfigurationError, AuditDataError, collect_audit_data
from .models import AuditRequest
from .report import (
    build_audit_report,
    render_audit_pdf,
    render_audit_report_html,
)

logger = logging.getLogger(__name__)

AUDIT_BUCKET = "audit-reports"
WORKER_ID_PREFIX = "audit-worker"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _worker_id() -> str:
    host = socket.gethostname()[:24]
    return f"{WORKER_ID_PREFIX}:{host}:{uuid.uuid4().hex[:8]}"[:64]


def _max_attempts() -> int:
    return max(1, min(10, int(getattr(settings, "AUDIT_MAX_ATTEMPTS", 3) or 3)))


def _safe_filename(row: AuditRequest, report: dict[str, Any]) -> str:
    business = str((report.get("business") or {}).get("name") or "")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", business, flags=re.UNICODE).strip("-")[:40]
    if not slug:
        slug = "business"
    date = str(report.get("generated_at") or "")[:10] or _utcnow().date().isoformat()
    return f"sayvors-audit-{slug}-{date}.pdf"


def _clean_subject(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()[:200]


_GRADE_LABELS = {
    "excellent": ("Excellent", "ممتاز"),
    "good": ("Good", "جيد"),
    "fair": ("Fair", "متوسط"),
    "weak": ("Weak", "ضعيف"),
    "not_started": ("Not set up yet", "غير مُهيأ بعد"),
}


async def enqueue_audit_report_email(
    db: AsyncSession,
    row: AuditRequest,
    *,
    pdf_bytes: bytes | None = None,
    now: datetime | None = None,
    resend: bool = False,
) -> str | None:
    """Queue the report email (PDF attached) and update email bookkeeping."""
    stamp = now or _utcnow()
    report = dict(row.audit_report or {})
    if not row.report_pdf_key and pdf_bytes is None:
        raise ValueError("Audit report PDF has not been generated yet.")
    if pdf_bytes is None:
        pdf_bytes = await asyncio.to_thread(get_doc, AUDIT_BUCKET, row.report_pdf_key)
    max_bytes = max(1024 * 64, int(getattr(settings, "AUDIT_REPORT_MAX_BYTES", 10 * 1024 * 1024) or 10 * 1024 * 1024))
    if len(pdf_bytes) > max_bytes:
        raise ValueError("Audit report PDF exceeds the email attachment size cap.")
    language = "ar" if str(report.get("language") or row.locale or "en").startswith("ar") else "en"
    business_name = str((report.get("business") or {}).get("name") or "").strip() or (
        "نشاطك" if language == "ar" else "your business"
    )
    grade_key = str(report.get("grade") or "not_started")
    grade_en, grade_ar = _GRADE_LABELS.get(grade_key, (grade_key, grade_key))
    grade_label = grade_ar if language == "ar" else grade_en
    recommendations = [
        str(item.get("text") or item.get("text_en") or "")
        for item in (report.get("recommendations") or [])
        if isinstance(item, dict)
    ][:5]
    base = (settings.FRONTEND_URL or "https://sayvors.com").rstrip("/")
    html = email_templates.audit_report_email(
        name=row.name,
        business_name=business_name,
        locale=language,
        score=report.get("score"),
        grade=grade_label,
        summary=str(report.get("summary") or ""),
        recommendations=recommendations,
        frontend_url=base,
        support_email="it@sayvors.com",
        help_url=base,
        privacy_url=f"{base}/privacy",
    )
    if language == "ar":
        subject = _clean_subject(f"تقرير Sayvors لتدقيق الحضور الرقمي — {business_name}")
        text = (
            f"مرحباً {row.name}،\n\n"
            f"تقرير تدقيق الحضور الرقمي لنشاط {business_name} جاهز ومرفق كملف PDF.\n"
            f"{report.get('summary') or ''}\n\n"
            "هذا التدقيق إرشادي ولا يضمن الترتيب أو المبيعات أو استجابة Google.\n"
            "Sayvors · sayvors.com"
        )
    else:
        subject = _clean_subject(f"Your Sayvors audit report — {business_name}")
        text = (
            f"Hi {row.name},\n\n"
            f"Your free online presence audit for {business_name} is attached as a PDF.\n"
            f"{report.get('summary') or ''}\n\n"
            "This audit is an advisory checklist and does not guarantee rankings, "
            "revenue or Google action. Sayvors is not affiliated with Google.\n"
            "Sayvors · sayvors.com"
        )
    attachment = [{
        "filename": _safe_filename(row, report),
        "content": base64.b64encode(pdf_bytes).decode("ascii"),
    }]
    key = (
        f"audit-report:{row.id}:resend:{uuid.uuid4().hex[:12]}"
        if resend else f"audit-report:{row.id}"
    )
    outbox_id = await enqueue_email(
        db,
        to=row.email,
        subject=subject,
        html=html,
        text=text,
        kind="notification",
        tenant_id=None,
        idempotency_key=key[:160],
        attachments=attachment,
        headers={"X-Sayvors-Audit": row.id},
    )
    fresh = await db.get(AuditRequest, row.id)
    if fresh is None:
        return outbox_id
    if outbox_id:
        fresh.email_outbox_id = outbox_id
        fresh.email_status = "queued"
        fresh.emailed_at = stamp
        fresh.email_error = None
        fresh.status = "emailed"
        fresh.last_error = None
    else:
        fresh.email_status = "suppressed"
        fresh.email_error = "Recipient is suppressed for this email kind."
        fresh.status = "report_ready"
    fresh.updated_at = stamp
    db.add(fresh)
    await db.commit()
    await db.refresh(fresh)
    return outbox_id


async def _notify_admin(db: AsyncSession, row: AuditRequest, *, failed: bool, detail: str = "") -> None:
    try:
        from ..admin.service import create_admin_notification

        if failed:
            await create_admin_notification(
                db,
                kind="audit_request",
                severity="warn",
                title=f"Audit failed: {row.name}"[:200],
                body=detail[:1000] or "Audit job failed.",
                href="/audit-requests",
            )
        else:
            report = dict(row.audit_report or {})
            score = report.get("score")
            score_text = f"{score}/100" if score is not None else "not set up yet"
            await create_admin_notification(
                db,
                kind="audit_request",
                severity="info",
                title=f"Audit report ready: {row.name}"[:200],
                body=f"{score_text} · {row.email} · email queued",
                href="/audit-requests",
            )
    except Exception as exc:  # noqa: BLE001 - notification is best effort
        logger.warning(
            "Audit admin notification failed lead=%s: %s", row.id, type(exc).__name__
        )
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass


async def _record_failure(
    db: AsyncSession,
    lead_id: str,
    error: str,
    *,
    now: datetime,
    terminal: bool | None = None,
) -> dict[str, Any]:
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001
        pass
    fresh = await db.get(AuditRequest, lead_id)
    if fresh is None:
        return {"id": lead_id, "status": "missing"}
    attempts = int(fresh.attempts or 0)
    is_terminal = bool(terminal) if terminal is not None else attempts >= _max_attempts()
    fresh.status = "failed"
    fresh.claimed_at = None
    fresh.claimed_by = None
    fresh.last_error = str(error)[:1000]
    fresh.updated_at = now
    if is_terminal:
        fresh.next_attempt_at = None
        fresh.completed_at = now
    else:
        base = max(30, int(getattr(settings, "AUDIT_RETRY_BACKOFF_SECONDS", 300) or 300))
        delay = min(3600, base * (2 ** max(0, attempts - 1)))
        fresh.next_attempt_at = now + timedelta(seconds=delay)
    db.add(fresh)
    await db.commit()
    await db.refresh(fresh)
    if is_terminal:
        await _notify_admin(db, fresh, failed=True, detail=str(error)[:500])
    return {"id": lead_id, "status": "failed", "terminal": is_terminal}


async def process_audit_request(
    db: AsyncSession,
    row: AuditRequest,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run collection -> report -> PDF -> storage -> email for one claimed lead."""
    stamp = now or _utcnow()
    lead_id = row.id
    try:
        snapshot = await collect_audit_data(row, now=stamp)
        report = build_audit_report(snapshot)
        html = render_audit_report_html(report)
        pdf_bytes, renderer = await render_audit_pdf(html, report)
        max_bytes = max(1024 * 64, int(getattr(settings, "AUDIT_REPORT_MAX_BYTES", 10 * 1024 * 1024) or 10 * 1024 * 1024))
        if len(pdf_bytes) > max_bytes:
            raise AuditDataError(
                f"Audit PDF exceeds size cap ({len(pdf_bytes)} bytes)."
            )
        report["pdf_renderer"] = renderer
        report["pdf_size_bytes"] = len(pdf_bytes)
        html_key = f"{lead_id}/report.html"
        pdf_key = f"{lead_id}/report.pdf"
        await asyncio.to_thread(put_doc, AUDIT_BUCKET, html_key, html.encode("utf-8"))
        await asyncio.to_thread(put_doc, AUDIT_BUCKET, pdf_key, pdf_bytes)
        row.audit_report = report
        row.report_html_key = html_key
        row.report_pdf_key = pdf_key
        row.report_generated_at = stamp
        row.completed_at = stamp
        row.status = "report_ready"
        row.claimed_at = None
        row.claimed_by = None
        row.next_attempt_at = None
        row.last_error = None
        row.updated_at = stamp
        db.add(row)
        await db.commit()
        await db.refresh(row)
    except AuditConfigurationError as exc:
        logger.warning("Audit configuration error lead=%s: %s", lead_id, str(exc)[:200])
        return await _record_failure(db, lead_id, str(exc), now=stamp, terminal=True)
    except (AuditDataError, Exception) as exc:  # noqa: BLE001 - always recorded
        logger.warning(
            "Audit job failed lead=%s: %s: %s",
            lead_id,
            type(exc).__name__,
            str(exc)[:200],
        )
        return await _record_failure(
            db, lead_id, f"{type(exc).__name__}: {exc}", now=stamp
        )

    try:
        outbox_id = await enqueue_audit_report_email(
            db, row, pdf_bytes=pdf_bytes, now=stamp
        )
    except Exception as exc:  # noqa: BLE001 - report still available for resend
        logger.warning(
            "Audit report email queue failed lead=%s: %s",
            lead_id,
            type(exc).__name__,
        )
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        fresh = await db.get(AuditRequest, lead_id)
        if fresh is not None:
            fresh.email_status = "failed"
            fresh.email_error = f"Email queue failed: {type(exc).__name__}"[:500]
            fresh.status = "report_ready"
            fresh.updated_at = stamp
            db.add(fresh)
            await db.commit()
            await db.refresh(fresh)
            row = fresh
        return {
            "id": lead_id,
            "status": "report_ready",
            "emailed": False,
            "error": type(exc).__name__,
        }
    fresh = await db.get(AuditRequest, lead_id)
    if fresh is not None:
        row = fresh
        await _notify_admin(db, row, failed=False)
    return {
        "id": lead_id,
        "status": row.status if row is not None else "emailed",
        "emailed": bool(outbox_id),
        "outbox_id": outbox_id,
    }


async def run_audit_sweep(
    *,
    now: datetime | None = None,
    batch_size: int | None = None,
    concurrency: int | None = None,
    session_factory=None,
) -> dict[str, int]:
    """Claim and process one bounded batch of due audit requests."""
    current = now or _utcnow()
    factory = session_factory or async_session
    totals = {
        "claimed": 0,
        "processed": 0,
        "emailed": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
    }
    if not bool(getattr(settings, "AUDIT_WORKER_ENABLED", True)):
        return totals
    size = max(
        1,
        min(
            200,
            int(
                batch_size
                if batch_size is not None
                else (getattr(settings, "AUDIT_BATCH_SIZE", 20) or 20)
            ),
        ),
    )
    workers = max(
        1,
        min(
            16,
            int(
                concurrency
                if concurrency is not None
                else (getattr(settings, "AUDIT_CONCURRENCY", 2) or 2)
            ),
        ),
    )
    attempts_cap = _max_attempts()
    lease_cutoff = current - timedelta(
        seconds=max(60, int(getattr(settings, "AUDIT_LEASE_SECONDS", 600) or 600))
    )
    worker_id = _worker_id()
    claimed_ids: list[str] = []
    async with factory() as db:
        due = or_(
            and_(
                AuditRequest.status == "received",
                or_(
                    AuditRequest.next_attempt_at.is_(None),
                    AuditRequest.next_attempt_at <= current,
                ),
            ),
            # Terminal failures have next_attempt_at=NULL and are only
            # re-queued by an explicit admin "Run again".
            and_(
                AuditRequest.status == "failed",
                AuditRequest.next_attempt_at.is_not(None),
                AuditRequest.next_attempt_at <= current,
            ),
            and_(
                AuditRequest.status == "auditing",
                AuditRequest.claimed_at.is_not(None),
                AuditRequest.claimed_at < lease_cutoff,
            ),
        )
        candidates = list(
            (
                await db.execute(
                    select(
                        AuditRequest.id,
                        AuditRequest.status,
                        AuditRequest.attempts,
                    )
                    .where(AuditRequest.attempts < attempts_cap, due)
                    .order_by(AuditRequest.created_at, AuditRequest.id)
                    .limit(size)
                )
            ).all()
        )
        for lead_id, old_status, old_attempts in candidates:
            result = await db.execute(
                update(AuditRequest)
                .where(
                    AuditRequest.id == lead_id,
                    AuditRequest.status == old_status,
                    AuditRequest.attempts == old_attempts,
                )
                .values(
                    status="auditing",
                    claimed_at=current,
                    claimed_by=worker_id,
                    attempts=int(old_attempts or 0) + 1,
                    started_at=func.coalesce(AuditRequest.started_at, current),
                    next_attempt_at=None,
                    updated_at=current,
                )
            )
            if (result.rowcount or 0) == 1:
                claimed_ids.append(lead_id)
        await db.commit()
    totals["claimed"] = len(claimed_ids)
    if not claimed_ids:
        return totals
    semaphore = asyncio.Semaphore(workers)

    async def _one(lead_id: str) -> dict[str, Any]:
        async with semaphore:
            try:
                async with factory() as db:
                    row = await db.get(AuditRequest, lead_id)
                    if row is None or row.status != "auditing" or row.claimed_by != worker_id:
                        return {"id": lead_id, "skipped": True}
                    return await process_audit_request(db, row, now=current)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate one lead
                logger.exception("Audit worker task crashed lead=%s: %s", lead_id, exc)
                return {"id": lead_id, "error": str(exc)[:200]}

    results = await asyncio.gather(*(_one(lead_id) for lead_id in claimed_ids))
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("error"):
            totals["errors"] += 1
        elif result.get("skipped"):
            totals["skipped"] += 1
        elif result.get("status") == "failed":
            totals["failed"] += 1
        else:
            totals["processed"] += 1
            if result.get("emailed"):
                totals["emailed"] += 1
    logger.info(
        "Audit sweep: claimed=%d processed=%d emailed=%d failed=%d errors=%d",
        totals["claimed"],
        totals["processed"],
        totals["emailed"],
        totals["failed"],
        totals["errors"],
    )
    return totals


async def run_audit_worker() -> None:
    """Worker loop registered as ``audit-worker``."""
    tick = max(5, int(getattr(settings, "AUDIT_WORKER_TICK_SECONDS", 20) or 20))
    logger.info("Audit worker started (tick=%ds)", tick)
    while True:
        try:
            await run_audit_sweep()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Audit sweep failed")
        await asyncio.sleep(tick)
