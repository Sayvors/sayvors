"""Serve stored MCP chart PNGs through short-lived signed URLs."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_db
from .chart_store import load_chart_png, verify_chart_signature
from .models import McpChartArtifact

router = APIRouter(tags=["mcp-charts"])


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@router.get("/api/v1/mcp/charts/{chart_id}.png")
async def get_chart_png(
    chart_id: str,
    exp: int,
    sig: str,
    db: AsyncSession = Depends(get_db),
):
    if not verify_chart_signature(chart_id, exp, sig):
        raise HTTPException(403, "Invalid or expired chart link")
    artifact = await db.get(McpChartArtifact, chart_id)
    if artifact is None:
        raise HTTPException(404, "Chart not found")
    if _utc(artifact.expires_at) <= datetime.now(UTC):
        raise HTTPException(410, "Chart expired")
    try:
        data = await load_chart_png(artifact)
    except FileNotFoundError:
        raise HTTPException(404, "Chart not found") from None
    except Exception as exc:
        raise HTTPException(503, "Chart storage unavailable") from exc
    return Response(
        content=data,
        media_type=artifact.mime_type or "image/png",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
