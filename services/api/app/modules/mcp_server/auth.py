"""MCP authentication: a per-tenant bearer token, resolved to a tenant.

The MCP spec's OAuth flow is one option; a personal access token is the one
that works with every client today (ChatGPT connectors, Claude, Gemini, Siri
shortcuts) and is what the tenant creates in Settings -> Connections. The
token IS the tenant boundary: every tool reads the tenant from the context
this middleware sets, never from a tool argument.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from contextvars import ContextVar
from datetime import datetime, timezone

from sqlalchemy import select

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "svm_"
_last_used_update: dict[str, datetime] = {}
_LAST_USED_THROTTLE_SECONDS = 300


def hash_token(raw: str) -> str:
    return hashlib.sha256((raw or "").encode()).hexdigest()


def new_token() -> tuple[str, str, str]:
    """(raw token, prefix, hash). The raw value is shown once and never stored."""
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return raw, raw[:12], hash_token(raw)


# The tenant of the request being served. Set by the middleware, read by tools.
_current_tenant: ContextVar[str | None] = ContextVar("mcp_tenant", default=None)


def current_tenant() -> str:
    tenant = _current_tenant.get()
    if not tenant:
        raise RuntimeError("No authenticated MCP tenant in this request")
    return tenant


async def resolve_token(raw: str) -> str | None:
    """The tenant id for a live token, or None. Best effort on DB errors."""
    if not raw or not raw.startswith(TOKEN_PREFIX):
        return None
    from ...database import async_session
    from .models import McpToken

    digest = hash_token(raw)
    try:
        async with async_session() as db:
            row = (
                await db.execute(
                    select(McpToken).where(
                        McpToken.token_hash == digest,
                        McpToken.revoked_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            # Throttled write: "last used" is useful, a write per request is not.
            now = datetime.now(timezone.utc)
            seen = _last_used_update.get(row.id)
            if seen is None or (now - seen).total_seconds() > _LAST_USED_THROTTLE_SECONDS:
                row.last_used_at = now
                await db.commit()
                _last_used_update[row.id] = now
            return row.tenant_id
    except Exception as e:  # noqa: BLE001 - an auth store failure is a 401, not a 500
        logger.warning("MCP token lookup failed: %s", e)
        return None


def _bearer(scope) -> str:
    for name, value in scope.get("headers") or []:
        if name.lower() == b"authorization":
            text = value.decode("latin-1").strip()
            if text.lower().startswith("bearer "):
                return text[7:].strip()
    return ""


class McpAuthMiddleware:
    """ASGI gate in front of the MCP app: Bearer token -> tenant context."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        tenant = await resolve_token(_bearer(scope))
        if tenant is None:
            body = b'{"error":"unauthorized"}'
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b'Bearer realm="sayvors-mcp"'),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return
        ctx = _current_tenant.set(tenant)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_tenant.reset(ctx)
