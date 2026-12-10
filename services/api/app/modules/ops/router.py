"""Internal operations webhooks (Prometheus / Alertmanager).

Reachable only on the compose network with a shared bearer secret; the
public API hostname is not routed here by Caddy. Alerts become durable
admin-console notifications (the bell) and, when configured, an ops email.
"""
from __future__ import annotations

import hmac
import json
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/ops", tags=["ops"])

MAX_ALERTS_PER_WEBHOOK = 20


def _authorized(authorization: str | None) -> bool:
    secret = (settings.ALERT_WEBHOOK_SECRET or "").strip()
    if not secret:
        return False
    presented = (authorization or "").removeprefix("Bearer ").strip()
    return bool(presented) and hmac.compare_digest(presented, secret)


@router.post("/alerts")
async def receive_alerts(
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Accept an Alertmanager webhook and fan it into admin notifications."""
    from ...core.http import PayloadTooLarge, read_capped_body

    try:
        raw = await read_capped_body(request, 1_000_000)
    except PayloadTooLarge:
        raise HTTPException(status_code=413, detail="Payload too large.") from None
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid payload.")
    if not (settings.ALERT_WEBHOOK_SECRET or "").strip():
        raise HTTPException(status_code=503, detail="Alert webhook not configured")
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="Unauthorized")

    alerts = [
        alert
        for alert in payload.get("alerts", [])
        if isinstance(alert, dict) and alert.get("status") == "firing"
    ][:MAX_ALERTS_PER_WEBHOOK]
    if not alerts:
        return {"ok": True, "notified": 0}

    lines: list[str] = []
    critical = False
    for alert in alerts:
        labels = alert.get("labels") or {}
        annotations = alert.get("annotations") or {}
        if labels.get("severity") == "critical":
            critical = True
        name = labels.get("alertname") or "Alert"
        summary = annotations.get("summary") or ""
        description = annotations.get("description") or ""
        lines.append(f"{name}: {summary} {description}".strip())
    first = (alerts[0].get("labels") or {}).get("alertname") or "System alert"
    title = first + (f" (+{len(alerts) - 1} more)" if len(alerts) > 1 else "")
    body = "\n".join(lines)[:2000]

    from ..admin.service import create_admin_notification

    await create_admin_notification(
        db,
        kind="security",
        severity="crit" if critical else "warn",
        title=f"Alert: {title}"[:200],
        body=body,
        href="/",
    )

    if (settings.OPS_ALERT_EMAIL or "").strip():
        try:
            from ..email.service import send_ops_alert_email

            # fingerprint + startsAt keeps a repeat of the same alert distinct
            # from the original while deduping duplicate webhook deliveries.
            dedupe = (
                f"{alerts[0].get('fingerprint') or ''}:{alerts[0].get('startsAt') or ''}"
            )
            await send_ops_alert_email(
                settings.OPS_ALERT_EMAIL.strip(), title, body, dedupe_key=dedupe
            )
        except Exception:
            logger.exception("Ops alert email failed")

    return {"ok": True, "notified": len(alerts)}
