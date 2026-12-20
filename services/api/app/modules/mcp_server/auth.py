"""MCP authentication: a per-tenant bearer token, resolved to a tenant.

The MCP spec's OAuth flow is one option; a personal access token is the one
that works with every client today (ChatGPT connectors, Claude, Gemini, Siri
shortcuts) and is what the tenant creates in Settings -> Connections. The
token IS the tenant boundary: every tool reads the tenant from the context
this middleware sets, never from a tool argument.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from ...config import settings
from .constants import (
    ACCESS_TOKEN_PREFIX,
    PAT_PREFIX,
    READ_SCOPES,
    parse_auth_channel_scope,
    parse_scope_string,
)

logger = logging.getLogger(__name__)

TOKEN_PREFIX = PAT_PREFIX
_last_used_update: dict[str, datetime] = {}
_LAST_USED_THROTTLE_SECONDS = 300


def hash_token(raw: str) -> str:
    return hashlib.sha256((raw or "").encode()).hexdigest()


def new_token() -> tuple[str, str, str]:
    """(raw token, prefix, hash). The raw value is shown once and never stored."""
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return raw, raw[:12], hash_token(raw)


@dataclass(frozen=True)
class McpAuthIdentity:
    tenant_id: str
    scopes: frozenset[str]
    kind: str  # "pat" | "oauth"
    client_id: str | None = None
    # Stable id of the credential for audit/rate limits: the PAT row id or
    # the OAuth connection id (stable across access-token refreshes).
    credential_id: str | None = None
    # None = all locations; frozenset = restricted to these channel ids.
    channel_scope: frozenset[str] | None = None


@dataclass(frozen=True)
class McpCredential:
    kind: str
    credential_id: str | None = None
    client_id: str | None = None


# The tenant, scopes and credential of the request being served. Set by the
# middleware, read by tools and the tool wrapper.
_current_tenant: ContextVar[str | None] = ContextVar("mcp_tenant", default=None)
_current_scopes: ContextVar[frozenset[str] | None] = ContextVar("mcp_scopes", default=None)
_current_channel_scope: ContextVar[frozenset[str] | None] = ContextVar(
    "mcp_channel_scope", default=None
)
_current_credential: ContextVar[McpCredential | None] = ContextVar(
    "mcp_credential", default=None
)


def current_channel_scope() -> frozenset[str] | None:
    """Allowed channel ids for this credential, or None when unrestricted."""
    return _current_channel_scope.get()


def current_tenant() -> str:
    tenant = _current_tenant.get()
    if not tenant:
        raise RuntimeError("No authenticated MCP tenant in this request")
    return tenant


def current_scopes() -> frozenset[str]:
    scopes = _current_scopes.get()
    if scopes is not None:
        return scopes
    # Direct tool callers/tests set only the tenant context. Read tools still
    # work (the implicit scope is the read scope); any broader-scope tool is
    # denied because that scope is never implicit.
    return frozenset(READ_SCOPES) if _current_tenant.get() else frozenset()


def current_credential() -> McpCredential | None:
    """The credential serving this request, or None for direct test callers."""
    return _current_credential.get()


def _should_touch(key: str, now: datetime) -> bool:
    """Throttle last-used writes and bound the in-process memo."""
    seen = _last_used_update.get(key)
    if seen is not None and (now - seen).total_seconds() <= _LAST_USED_THROTTLE_SECONDS:
        return False
    if len(_last_used_update) > 50_000:
        cutoff = now.timestamp() - _LAST_USED_THROTTLE_SECONDS
        for stale in [
            name for name, at in _last_used_update.items()
            if at.timestamp() < cutoff
        ]:
            _last_used_update.pop(stale, None)
    _last_used_update[key] = now
    return True


async def _pat_identity(db, raw: str) -> McpAuthIdentity | None:
    from .models import McpToken

    digest = hash_token(raw)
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
    if _should_touch(f"pat:{row.id}", now):
        row.last_used_at = now
        await db.commit()
    scopes = frozenset(parse_scope_string(row.scopes))
    return McpAuthIdentity(
        tenant_id=row.tenant_id,
        scopes=scopes,
        kind="pat",
        credential_id=row.id,
        channel_scope=parse_auth_channel_scope(row.channel_scope),
    )


async def _oauth_identity(db, raw: str) -> McpAuthIdentity | None:
    from .models import McpOAuthAccessToken, McpOAuthConnection

    digest = hash_token(raw)
    row = (
        await db.execute(
            select(McpOAuthAccessToken).where(
                McpOAuthAccessToken.token_hash == digest,
                McpOAuthAccessToken.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    now = datetime.now(timezone.utc)
    expires = row.expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires is None or expires <= now:
        return None
    connection = await db.get(McpOAuthConnection, row.connection_id)
    if connection is None or connection.revoked_at is not None:
        return None
    if _should_touch(f"oauth:{row.id}", now):
        row.last_used_at = now
        connection.last_used_at = now
        await db.commit()
    # The access token row carries the granted scopes at issue time; refresh
    # rotation carries them forward onto new access tokens. Channel scope
    # lives on the connection so edits apply at once.
    scopes = frozenset(parse_scope_string(row.scopes))
    return McpAuthIdentity(
        tenant_id=row.tenant_id,
        scopes=scopes,
        kind="oauth",
        client_id=row.client_id,
        credential_id=connection.id,
        channel_scope=parse_auth_channel_scope(connection.channel_scope),
    )


async def _identity_in_session(db, raw: str) -> McpAuthIdentity | None:
    if raw.startswith(TOKEN_PREFIX):
        return await _pat_identity(db, raw)
    if raw.startswith(ACCESS_TOKEN_PREFIX):
        return await _oauth_identity(db, raw)
    return None


async def resolve_auth(raw: str) -> McpAuthIdentity | None:
    """Resolve either credential kind to its tenant + scopes + client."""
    if not raw or not raw.startswith((TOKEN_PREFIX, ACCESS_TOKEN_PREFIX)):
        return None
    from ...database import async_session

    try:
        async with async_session() as db:
            return await _identity_in_session(db, raw)
    except Exception as e:  # noqa: BLE001 - an auth store failure is a 401, not a 500
        logger.warning("MCP token lookup failed: %s", e)
        return None


async def resolve_auth_with_access(raw: str):
    """Resolve a credential and its live plan access in one DB session.

    The middleware uses this so a single indexed session both authenticates
    the credential and enforces plan access. Returns ``(identity, access)``;
    ``(None, None)`` means the credential itself is invalid/unreadable.
    """
    if not raw or not raw.startswith((TOKEN_PREFIX, ACCESS_TOKEN_PREFIX)):
        return None, None
    from ...database import async_session
    from .access import check_mcp_access

    try:
        async with async_session() as db:
            identity = await _identity_in_session(db, raw)
            if identity is None:
                return None, None
            access = await check_mcp_access(db, identity.tenant_id)
            return identity, access
    except Exception as e:  # noqa: BLE001 - fail closed with 401 on store failure
        logger.warning("MCP auth/access lookup failed: %s", e)
        return None, None


async def resolve_token(raw: str) -> str | None:
    """Backward-compatible tenant id resolver (PAT or OAuth access token)."""
    identity = await resolve_auth(raw)
    return identity.tenant_id if identity is not None else None


def _bearer(scope) -> str:
    for name, value in scope.get("headers") or []:
        if name.lower() == b"authorization":
            text = value.decode("latin-1").strip()
            if text.lower().startswith("bearer "):
                return text[7:].strip()
    return ""


def _public_base(scope) -> str:
    configured = (settings.PUBLIC_API_URL or "").strip().rstrip("/")
    if configured:
        return configured
    headers = {
        name.lower(): value.decode("latin-1")
        for name, value in (scope.get("headers") or [])
    }
    host = headers.get(b"host") or "localhost"
    return f"{scope.get('scheme') or 'http'}://{host}"


class McpAuthMiddleware:
    """ASGI gate in front of the MCP app: Bearer token -> tenant context."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        identity, access = await resolve_auth_with_access(_bearer(scope))
        if identity is None:
            base = _public_base(scope)
            metadata = f"{base}/.well-known/oauth-protected-resource/api/v1/mcp"
            body = b'{"error":"unauthorized"}'
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (
                        b"www-authenticate",
                        f'Bearer realm="sayvors-mcp", resource_metadata="{metadata}"'.encode(),
                    ),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return
        if access is None or not access.allowed:
            from .access import McpAccess

            denied = access or McpAccess(
                allowed=False,
                reason="access_check_failed",
                message=(
                    "Could not verify this workspace's Sayvors plan. "
                    "Try again shortly."
                ),
            )
            body = json.dumps(
                {
                    "error": "plan_inactive",
                    "reason": denied.reason,
                    "message": denied.message,
                }
            ).encode("utf-8")
            headers = [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ]
            if denied.http_status == 403:
                headers.append((b"x-entitlement-denied", b"plan"))
            else:
                headers.append((b"retry-after", b"5"))
            await send({
                "type": "http.response.start",
                "status": denied.http_status,
                "headers": headers,
            })
            await send({"type": "http.response.body", "body": body})
            return
        tenant_token = _current_tenant.set(identity.tenant_id)
        scopes_token = _current_scopes.set(identity.scopes)
        channel_scope_token = _current_channel_scope.set(identity.channel_scope)
        credential_token = _current_credential.set(
            McpCredential(
                kind=identity.kind,
                credential_id=identity.credential_id,
                client_id=identity.client_id,
            )
        )
        try:
            await self.app(scope, receive, send)
        finally:
            _current_credential.reset(credential_token)
            _current_channel_scope.reset(channel_scope_token)
            _current_scopes.reset(scopes_token)
            _current_tenant.reset(tenant_token)
