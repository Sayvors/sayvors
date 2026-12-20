"""Store MCP chart artifacts privately and sign short-lived download URLs.

The inline MCP image is the primary delivery; the stored PNG backs the signed
download URL shown to users and enables bounded retention cleanup.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from ...config import settings
from ...core import storage

logger = logging.getLogger(__name__)

MAX_TENANT_ARTIFACTS = 1000
_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")


def _chart_ttl_days() -> int:
    try:
        return max(1, int(settings.MCP_CHART_ARTIFACT_TTL_DAYS or 30))
    except (TypeError, ValueError):
        return 30


def _max_per_tenant() -> int:
    try:
        return max(1, int(settings.MCP_CHART_MAX_PER_TENANT or MAX_TENANT_ARTIFACTS))
    except (TypeError, ValueError):
        return MAX_TENANT_ARTIFACTS


def _secret() -> bytes:
    return (settings.JWT_SECRET or "sayvors-mcp-chart-signing").encode("utf-8")


def _sign(chart_id: str, exp: int) -> str:
    payload = f"mcp-chart:{chart_id}:{exp}".encode()
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()


def signed_chart_url(chart_id: str, exp: int) -> str:
    base = (settings.PUBLIC_API_URL or "").strip().rstrip("/")
    path = (
        f"/api/v1/mcp/charts/{chart_id}.png"
        f"?exp={int(exp)}&sig={_sign(chart_id, exp)}"
    )
    return f"{base}{path}" if base else path


def verify_chart_signature(chart_id: str, exp: int, sig: str) -> bool:
    if not chart_id or not sig or exp < int(time.time()):
        return False
    expected = _sign(chart_id, int(exp))
    return hmac.compare_digest(expected, str(sig))


def _tenant_bucket(tenant_id: str) -> str:
    safe = _SAFE_SEGMENT.sub("_", str(tenant_id or "tenant"))[:72]
    digest = hashlib.sha256(str(tenant_id or "").encode("utf-8")).hexdigest()[:8]
    return f"mcp-charts-{safe}-{digest}"


async def store_chart_artifact(
    db,
    tenant_id: str,
    *,
    png: bytes,
    width: int,
    height: int,
    chart_type: str,
    title: str,
    spec_hash: str | None = None,
):
    """Store the PNG privately; returns (artifact | None, signed_url | None)."""
    from .models import McpChartArtifact

    now = datetime.now(UTC)
    count = (
        await db.execute(
            select(func.count(McpChartArtifact.id)).where(
                McpChartArtifact.tenant_id == tenant_id,
                McpChartArtifact.expires_at > now,
            )
        )
    ).scalar() or 0
    if count >= _max_per_tenant():
        logger.info(
            "MCP chart artifact cap reached tenant=%s cap=%s; returning inline image only",
            tenant_id,
            _max_per_tenant(),
        )
        return None, None
    chart_id = str(uuid.uuid4())
    bucket = _tenant_bucket(tenant_id)
    filename = f"{chart_id}.png"
    try:
        await asyncio.to_thread(storage.put_doc, bucket, filename, png)
    except Exception as exc:  # noqa: BLE001 - inline image still succeeds
        logger.warning(
            "MCP chart artifact storage write failed tenant=%s chart=%s: %s",
            tenant_id,
            chart_id,
            exc,
        )
        return None, None
    expires_at = now + timedelta(days=_chart_ttl_days())
    row = McpChartArtifact(
        id=chart_id,
        tenant_id=tenant_id,
        chart_type=chart_type,
        title=(title or "")[:160],
        mime_type="image/png",
        storage_bucket=bucket,
        storage_filename=filename,
        byte_size=len(png),
        width=width,
        height=height,
        spec_hash=spec_hash,
        created_at=now,
        expires_at=expires_at,
    )
    db.add(row)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        try:
            await asyncio.to_thread(storage.delete_doc, bucket, filename)
        except Exception as exc:  # noqa: BLE001
            logger.warning("MCP chart artifact rollback cleanup failed: %s", exc)
        raise
    exp = int(expires_at.timestamp())
    return row, signed_chart_url(chart_id, exp)


async def load_chart_png(artifact) -> bytes:
    return await asyncio.to_thread(
        storage.get_doc, artifact.storage_bucket, artifact.storage_filename
    )


async def delete_artifact_file(artifact) -> None:
    try:
        await asyncio.to_thread(
            storage.delete_doc, artifact.storage_bucket, artifact.storage_filename
        )
    except Exception as exc:  # noqa: BLE001 - cleanup is best effort
        logger.warning(
            "MCP chart file cleanup failed chart=%s: %s", artifact.id, exc
        )
