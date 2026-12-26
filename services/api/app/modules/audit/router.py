"""Public audit-request webhook endpoint.

POST /webhooks/sayvors-audit accepts a signed JSON lead from the marketing
site, verifies the raw-body HMAC + timestamp, stores one idempotent row in
``audit_requests`` and notifies admins in the bell.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db
from ...core.http import PayloadTooLarge, read_capped_body
from . import service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["audit-webhook"])


@router.post("/sayvors-audit")
async def receive_sayvors_audit(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Accept an audit.requested webhook and save it as an admin lead."""
    try:
        raw_body = await read_capped_body(request, service.MAX_BODY_BYTES)
    except PayloadTooLarge:
        raise HTTPException(status_code=413, detail="Payload too large.") from None
    try:
        service.verify_signature(
            secret=getattr(settings, "AUDIT_WEBHOOK_SECRET", ""),
            timestamp=request.headers.get("x-sayvors-timestamp"),
            signature=request.headers.get("x-sayvors-signature"),
            raw_body=raw_body,
        )
    except service.WebhookNotConfiguredError:
        logger.error("Audit webhook rejected: AUDIT_WEBHOOK_SECRET is not configured")
        raise HTTPException(
            status_code=503, detail="Audit webhook is not configured."
        ) from None
    except service.WebhookAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    try:
        payload = json.loads(raw_body or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload.")
    delivery_id = request.headers.get("x-sayvors-delivery")
    if delivery_id and len(delivery_id.strip()) > service.MAX_DELIVERY_ID_LENGTH:
        raise HTTPException(status_code=400, detail="X-Sayvors-Delivery is too long.")
    try:
        row, created, dedupe = await service.store_audit_request(
            db,
            delivery_id=delivery_id,
            payload=payload,
            header_event=request.headers.get("x-sayvors-event"),
        )
    except service.AuditValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if created:
        await service.notify_admin_new_audit_request(db, row)
    return {
        "ok": True,
        "status": "received" if created else "duplicate",
        "id": row.id,
        "dedupe": dedupe,
    }
