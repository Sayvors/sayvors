"""MCP OAuth 2.1 authorization server (account linking for AI clients).

Flow (RFC 8414 / RFC 7591 / RFC 9728 / MCP authorization):
1. ``GET /.well-known/oauth-protected-resource[/api/v1/mcp]`` and
   ``GET /.well-known/oauth-authorization-server`` publish the endpoints.
2. A client registers once at ``POST /api/v1/mcp/oauth/register`` (DCR).
3. The user is sent to ``GET /api/v1/mcp/oauth/authorize`` which redirects to
   the Sayvors consent page; after sign-in + approval the API issues a
   short-lived single-use code bound to PKCE S256.
4. ``POST /api/v1/mcp/oauth/token`` exchanges the code for an opaque access
   token (1h) + rotating refresh token (30d). No cookies or CSRF are involved
   in the machine endpoints — client identity + PKCE prove the request.
5. Browsers manage and revoke grants through the normal cookie/CSRF APIs:
   ``GET /api/v1/mcp/oauth/connections`` and ``DELETE .../{id}``.

Personal access tokens (``svm_...``) remain supported for custom connectors
and CLI use; OAuth access tokens use prefix ``svo_at_``.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_db
from ..billing.entitlements import ENTITLEMENT_DENIED_HEADER
from ..team.context import TenantContext, require_owner
from .access import check_mcp_access, plan_error_detail
from .constants import (
    ACCESS_TOKEN_PREFIX,
    ADVERTISED_SCOPES,
    CODE_PREFIX,
    READ_SCOPE,
    REFRESH_TOKEN_PREFIX,
    join_scopes,
    parse_auth_channel_scope,
    validate_scope_string,
)
from .models import (
    McpOAuthAccessToken,
    McpOAuthClient,
    McpOAuthCode,
    McpOAuthConnection,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mcp-oauth"])

CODE_TTL_SECONDS = 300
ACCESS_TTL_SECONDS = 3600
REFRESH_TTL_SECONDS = 30 * 24 * 3600
MAX_REDIRECT_URIS = 10
MAX_REDIRECT_URI_LENGTH = 2000
_AUTH_METHODS = ("none", "client_secret_basic", "client_secret_post")
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


def _hash(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _new_token(prefix: str, nbytes: int = 32) -> str:
    return prefix + secrets.token_urlsafe(nbytes)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _base(request: Request | None = None) -> str:
    """The public API origin (never a localhost fallback in a deployed env)."""
    configured = (settings.PUBLIC_API_URL or "").strip().rstrip("/")
    if configured:
        return configured
    if request is not None:
        return str(request.base_url).rstrip("/")
    return "http://localhost:8000"


def _frontend_base() -> str:
    return (settings.FRONTEND_URL or "").strip().rstrip("/")


def resource_url(base: str) -> str:
    return f"{base.rstrip('/')}/api/v1/mcp"


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _with_query(url: str, params: Mapping[str, str | None]) -> str:
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    for key, value in params.items():
        if value is not None:
            query.append((key, value))
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


def _oauth_error(
    error: str,
    description: str,
    status_code: int = 400,
    *,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    response = JSONResponse(
        {
            "error": error,
            "error_description": description,
            # Readable `detail` lets the web consent page's apiFetch surface
            # the same message as its other errors.
            "detail": description,
        },
        status_code=status_code,
        headers=headers,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


def _oauth_plan_error(access) -> JSONResponse:
    """OAuth error for a workspace whose plan/trial has lapsed."""
    return _oauth_error(
        "access_denied",
        plan_error_detail(access),
        403,
        headers={ENTITLEMENT_DENIED_HEADER: "plan"},
    )


@dataclass
class _AuthorizeParams:
    client: McpOAuthClient
    client_id: str
    redirect_uri: str
    state: str | None
    code_challenge: str
    resource: str
    scopes: tuple[str, ...]


class AuthorizeError(Exception):
    def __init__(
        self,
        error: str,
        description: str,
        *,
        redirect_uri: str | None = None,
        state: str | None = None,
    ) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.redirect_uri = redirect_uri
        self.state = state


def _validate_redirect_uri(uri: object) -> str | None:
    if not isinstance(uri, str):
        return None
    value = uri.strip()
    if not value or len(value) > MAX_REDIRECT_URI_LENGTH:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.fragment or parts.username or parts.password:
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    if parts.scheme == "https":
        return value
    # Native/desktop MCP clients use loopback callbacks (RFC 8252 §7.3).
    if parts.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return value
    return None


async def _validate_authorize(
    db: AsyncSession, params: Mapping[str, str], base: str
) -> _AuthorizeParams:
    client_id = str(params.get("client_id") or "").strip()
    client = await db.get(McpOAuthClient, client_id) if client_id else None
    if client is None:
        raise AuthorizeError("invalid_client", "Unknown client_id.")
    redirect_uri = str(params.get("redirect_uri") or "").strip()
    if redirect_uri not in [str(u) for u in (client.redirect_uris or [])]:
        raise AuthorizeError(
            "invalid_request", "redirect_uri is not registered for this client."
        )
    state = params.get("state")
    if state is not None:
        state = str(state)
        if len(state) > 512:
            raise AuthorizeError(
                "invalid_request", "state is too long.", redirect_uri=redirect_uri
            )

    def fail(code: str, description: str) -> None:
        raise AuthorizeError(
            code, description, redirect_uri=redirect_uri, state=state
        )

    if str(params.get("response_type") or "") != "code":
        fail("unsupported_response_type", "Only response_type=code is supported.")
    method = str(params.get("code_challenge_method") or "")
    challenge = str(params.get("code_challenge") or "")
    if method != "S256":
        fail("invalid_request", "PKCE with code_challenge_method=S256 is required.")
    if not _PKCE_CHALLENGE_RE.fullmatch(challenge):
        fail("invalid_request", "Invalid code_challenge.")
    raw_scope = str(params.get("scope") or "").strip()
    try:
        scopes = validate_scope_string(raw_scope)
    except ValueError as exc:
        fail("invalid_scope", str(exc))
    resource = str(params.get("resource") or "").strip() or resource_url(base)
    if resource.rstrip("/") != resource_url(base).rstrip("/"):
        fail("invalid_target", "resource does not match this MCP server.")
    return _AuthorizeParams(
        client=client,
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
        resource=resource_url(base),
        scopes=scopes,
    )


def _error_redirect(exc: AuthorizeError, base: str) -> str | None:
    if not exc.redirect_uri:
        return None
    return _with_query(
        exc.redirect_uri,
        {
            "error": exc.error,
            "error_description": exc.description,
            "state": exc.state,
            "iss": base,
        },
    )


# ── Discovery metadata (public) ─────────────────────────────────────────────


def _resource_metadata(request: Request) -> dict:
    base = _base(request)
    return {
        "resource": resource_url(base),
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": list(ADVERTISED_SCOPES),
        "resource_documentation": f"{resource_url(base)}/docs",
    }


def _authorization_server_metadata(request: Request) -> dict:
    base = _base(request)
    oauth = f"{resource_url(base)}/oauth"
    return {
        "issuer": base,
        "authorization_endpoint": f"{oauth}/authorize",
        "token_endpoint": f"{oauth}/token",
        "registration_endpoint": f"{oauth}/register",
        "revocation_endpoint": f"{oauth}/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": list(_AUTH_METHODS),
        "revocation_endpoint_auth_methods_supported": list(_AUTH_METHODS),
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": list(ADVERTISED_SCOPES),
        "authorization_response_iss_parameter_supported": True,
        "service_documentation": f"{resource_url(base)}/docs",
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/api/v1/mcp")
async def oauth_protected_resource(request: Request):
    return JSONResponse(
        _resource_metadata(request),
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/.well-known/oauth-authorization-server")
async def oauth_authorization_server(request: Request):
    return JSONResponse(
        _authorization_server_metadata(request),
        headers={"Cache-Control": "public, max-age=300"},
    )


# ── Dynamic client registration ─────────────────────────────────────────────


@router.post("/api/v1/mcp/oauth/register")
async def register_client(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - malformed JSON is a client error
        return _oauth_error(
            "invalid_client_metadata", "Request body must be JSON.", 400
        )
    if not isinstance(body, dict):
        return _oauth_error(
            "invalid_client_metadata", "Request body must be a JSON object.", 400
        )
    redirect_uris = body.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        return _oauth_error(
            "invalid_redirect_uri", "redirect_uris must be a non-empty list.", 400
        )
    if len(redirect_uris) > MAX_REDIRECT_URIS:
        return _oauth_error(
            "invalid_redirect_uri",
            f"At most {MAX_REDIRECT_URIS} redirect URIs are allowed.",
            400,
        )
    clean_uris: list[str] = []
    for uri in redirect_uris:
        normalized = _validate_redirect_uri(uri)
        if normalized is None:
            return _oauth_error(
                "invalid_redirect_uri",
                "Each redirect URI must be absolute HTTPS, or HTTP on localhost/127.0.0.1/[::1], without a fragment.",
                400,
            )
        if normalized not in clean_uris:
            clean_uris.append(normalized)
    method = str(body.get("token_endpoint_auth_method") or "none").strip()
    if method not in _AUTH_METHODS:
        return _oauth_error(
            "invalid_client_metadata",
            "token_endpoint_auth_method must be none, client_secret_basic or client_secret_post.",
            400,
        )
    grant_types = body.get("grant_types") or ["authorization_code", "refresh_token"]
    if not isinstance(grant_types, list) or any(
        gt not in ("authorization_code", "refresh_token") for gt in grant_types
    ):
        return _oauth_error(
            "invalid_client_metadata", "Unsupported grant_types.", 400
        )
    response_types = body.get("response_types") or ["code"]
    if not isinstance(response_types, list) or response_types != ["code"]:
        return _oauth_error(
            "invalid_client_metadata", "Only response_types=['code'] is supported.", 400
        )
    raw_scope = str(body.get("scope") or READ_SCOPE)
    try:
        scopes = validate_scope_string(raw_scope)
    except ValueError as exc:
        return _oauth_error("invalid_client_metadata", str(exc), 400)
    client_name = str(body.get("client_name") or "MCP client").strip()[:120]
    if not client_name:
        client_name = "MCP client"

    client_id = "sv_mcp_" + secrets.token_urlsafe(16)
    secret: str | None = None
    if method in ("client_secret_basic", "client_secret_post"):
        secret = "sv_cs_" + secrets.token_urlsafe(32)
    db.add(
        McpOAuthClient(
            client_id=client_id,
            client_name=client_name,
            redirect_uris=clean_uris,
            token_endpoint_auth_method=method,
            client_secret_hash=_hash(secret) if secret else None,
        )
    )
    await db.commit()
    payload: dict = {
        "client_id": client_id,
        "client_id_issued_at": int(time.time()),
        "client_name": client_name,
        "redirect_uris": clean_uris,
        "grant_types": grant_types,
        "response_types": ["code"],
        "token_endpoint_auth_method": method,
        "scope": join_scopes(scopes),
    }
    if secret is not None:
        payload["client_secret"] = secret
        payload["client_secret_expires_at"] = 0
    response = JSONResponse(payload, status_code=201)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


# ── Authorization endpoint (redirects to the Sayvors consent page) ──────────


@router.get("/api/v1/mcp/oauth/authorize")
async def authorize_redirect(
    request: Request, db: AsyncSession = Depends(get_db)
):
    base = _base(request)
    try:
        auth = await _validate_authorize(db, request.query_params, base)
    except AuthorizeError as exc:
        target = _error_redirect(exc, base)
        if target:
            return RedirectResponse(target, status_code=302)
        return _oauth_error(exc.error, exc.description, 400)
    frontend = _frontend_base()
    if not frontend:
        return _oauth_error(
            "server_error", "FRONTEND_URL is not configured.", 500
        )
    query: dict[str, str] = {
        "client_id": auth.client_id,
        "redirect_uri": auth.redirect_uri,
        "response_type": "code",
        "code_challenge": auth.code_challenge,
        "code_challenge_method": "S256",
        "scope": join_scopes(auth.scopes),
        "resource": auth.resource,
    }
    if auth.state is not None:
        query["state"] = auth.state
    return RedirectResponse(
        f"{frontend}/mcp/authorize?{urlencode(query)}", status_code=302
    )


class AuthorizeDecisionIn(BaseModel):
    decision: str = Field(pattern="^(allow|deny)$")
    client_id: str = Field(min_length=1, max_length=80)
    redirect_uri: str = Field(min_length=1, max_length=MAX_REDIRECT_URI_LENGTH)
    response_type: str = Field(default="code", max_length=32)
    code_challenge: str = Field(min_length=1, max_length=128)
    code_challenge_method: str = Field(default="S256", max_length=16)
    scope: str = Field(default=READ_SCOPE, max_length=200)
    channel_scope: list[str] | None = Field(default=None, max_length=100)
    resource: str | None = Field(default=None, max_length=500)
    state: str | None = Field(default=None, max_length=512)


@router.get("/api/v1/mcp/oauth/authorize/info")
async def authorize_info(
    request: Request,
    ctx: TenantContext = Depends(require_owner()),
    db: AsyncSession = Depends(get_db),
):
    base = _base(request)
    try:
        auth = await _validate_authorize(db, request.query_params, base)
    except AuthorizeError as exc:
        return _oauth_error(exc.error, exc.description, 400)
    access = await check_mcp_access(db, ctx.tenant_id)
    if not access.allowed:
        raise HTTPException(
            403,
            detail=plan_error_detail(access),
            headers={ENTITLEMENT_DENIED_HEADER: "plan"},
        )
    user = ctx.user
    workspace_name = (
        f"{getattr(user, 'first_name', '') or ''} {getattr(user, 'last_name', '') or ''}".strip()
        or getattr(user, "email", "")
        or "Sayvors workspace"
    )
    from .scope import channel_scope_options

    return {
        "client_id": auth.client_id,
        "client_name": auth.client.client_name,
        "redirect_uri": auth.redirect_uri,
        "scopes": list(auth.scopes),
        "resource": auth.resource,
        "issuer": base,
        "workspace_name": workspace_name,
        "channels": await channel_scope_options(db, ctx.tenant_id),
    }


@router.post("/api/v1/mcp/oauth/authorize/decision")
async def authorize_decision(
    body: AuthorizeDecisionIn,
    request: Request,
    ctx: TenantContext = Depends(require_owner()),
    db: AsyncSession = Depends(get_db),
):
    base = _base(request)
    params = body.model_dump()
    try:
        auth = await _validate_authorize(db, params, base)
    except AuthorizeError as exc:
        return _oauth_error(exc.error, exc.description, 400)
    access = await check_mcp_access(db, ctx.tenant_id)
    if not access.allowed:
        raise HTTPException(
            403,
            detail=plan_error_detail(access),
            headers={ENTITLEMENT_DENIED_HEADER: "plan"},
        )
    user = ctx.user
    if body.decision == "deny":
        target = _with_query(
            auth.redirect_uri,
            {
                "error": "access_denied",
                "error_description": "The user denied the authorization request.",
                "state": auth.state,
                "iss": base,
            },
        )
        return {"redirect_to": target}
    from .scope import validate_channel_scope

    try:
        channel_scope = await validate_channel_scope(
            db, ctx.tenant_id, body.channel_scope
        )
    except ValueError as exc:
        return _oauth_error("invalid_request", str(exc), 400)
    now = datetime.now(timezone.utc)
    code_raw = _new_token(CODE_PREFIX)
    db.add(
        McpOAuthCode(
            code_hash=_hash(code_raw),
            client_id=auth.client_id,
            tenant_id=ctx.tenant_id,
            user_id=user.id,
            redirect_uri=auth.redirect_uri,
            code_challenge=auth.code_challenge,
            scopes=join_scopes(auth.scopes),
            channel_scope=channel_scope,
            resource=auth.resource,
            expires_at=now + timedelta(seconds=CODE_TTL_SECONDS),
        )
    )
    await db.commit()
    target = _with_query(
        auth.redirect_uri,
        {"code": code_raw, "state": auth.state, "iss": base},
    )
    return {"redirect_to": target}


# ── Token + revocation endpoints (machine-to-machine) ───────────────────────


async def _authenticate_client(
    request: Request, db: AsyncSession, form: Mapping[str, object]
) -> tuple[McpOAuthClient | None, JSONResponse | None]:
    auth_header = request.headers.get("authorization") or ""
    client_id = ""
    client_secret: str | None = None
    used_basic = False
    if auth_header.lower().startswith("basic "):
        used_basic = True
        try:
            raw = base64.b64decode(auth_header.split(None, 1)[1].strip()).decode("utf-8")
            raw_id, sep, raw_secret = raw.partition(":")
            if not sep:
                raise ValueError("missing separator")
            client_id = unquote(raw_id)
            client_secret = unquote(raw_secret)
        except Exception:  # noqa: BLE001 - malformed auth header
            return None, _oauth_error(
                "invalid_client",
                "Invalid client authentication.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
        form_client_id = str(form.get("client_id") or "")
        if form_client_id and form_client_id != client_id:
            return None, _oauth_error(
                "invalid_client",
                "client_id mismatch.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
    else:
        client_id = str(form.get("client_id") or "")
        secret = form.get("client_secret")
        client_secret = str(secret) if secret else None
    client = await db.get(McpOAuthClient, client_id) if client_id else None
    if client is None:
        return None, _oauth_error(
            "invalid_client",
            "Unknown client.",
            401,
            headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
        )
    method = client.token_endpoint_auth_method or "none"
    if method == "none":
        # Public clients rely on PKCE. A supplied secret is not valid for them.
        if used_basic and client_secret:
            return None, _oauth_error(
                "invalid_client",
                "This client does not use a client secret.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
    else:
        if method == "client_secret_basic" and not used_basic:
            return None, _oauth_error(
                "invalid_client",
                "client_secret_basic authentication is required.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
        if method == "client_secret_post" and used_basic:
            return None, _oauth_error(
                "invalid_client",
                "client_secret_post authentication is required.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
        if not client_secret or not client.client_secret_hash:
            return None, _oauth_error(
                "invalid_client",
                "Missing client secret.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
        if not hmac.compare_digest(_hash(client_secret), client.client_secret_hash):
            return None, _oauth_error(
                "invalid_client",
                "Invalid client secret.",
                401,
                headers={"WWW-Authenticate": 'Basic realm="sayvors-mcp"'},
            )
    return client, None


def _token_response(
    access_token: str, refresh_token: str, scopes: str
) -> JSONResponse:
    response = JSONResponse(
        {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": ACCESS_TTL_SECONDS,
            "refresh_token": refresh_token,
            "scope": scopes,
        }
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


async def _issue_tokens(
    db: AsyncSession,
    *,
    client_id: str,
    tenant_id: str,
    user_id: str,
    scopes: str,
    resource: str,
    channel_scope: list[str] | None = None,
    connection_id: str | None = None,
    refresh_raw: str | None = None,
    now: datetime | None = None,
) -> tuple[str, str, str]:
    """Create/rotate a connection and insert a fresh access token.

    Returns (connection_id, access_raw, refresh_raw). The caller commits.

    The access token has a database FK to the connection but no ORM
    relationship, so SQLAlchemy would otherwise be free to insert it first
    (mapper sort order) and PostgreSQL rejects that. The explicit flush makes
    the parent row exist first; SQLite tests don't enforce FKs and never saw it.
    """
    now = now or datetime.now(timezone.utc)
    access_raw = _new_token(ACCESS_TOKEN_PREFIX)
    refresh_raw = refresh_raw or _new_token(REFRESH_TOKEN_PREFIX, 40)
    if connection_id is None:
        connection_id = str(uuid.uuid4())
        connection = McpOAuthConnection(
            id=connection_id,
            client_id=client_id,
            tenant_id=tenant_id,
            user_id=user_id,
            scopes=scopes,
            channel_scope=channel_scope,
            resource=resource,
            refresh_token_hash=_hash(refresh_raw),
            refresh_expires_at=now + timedelta(seconds=REFRESH_TTL_SECONDS),
            last_used_at=now,
        )
        db.add(connection)
        await db.flush()
    db.add(
        McpOAuthAccessToken(
            token_hash=_hash(access_raw),
            connection_id=connection_id,
            client_id=client_id,
            tenant_id=tenant_id,
            user_id=user_id,
            scopes=scopes,
            resource=resource,
            expires_at=now + timedelta(seconds=ACCESS_TTL_SECONDS),
        )
    )
    return connection_id, access_raw, refresh_raw


async def _cas_rotate_refresh_token(
    db: AsyncSession,
    *,
    connection_id: str,
    client_id: str,
    old_hash: str,
    new_hash: str,
    now: datetime,
) -> bool:
    """Rotate one refresh token only if the presented hash is still current.

    Two concurrent refreshes with the same token both read the connection
    before either commits in the old flow; the last write won and the loser
    received a freshly minted token that was never stored. This compare-and-set
    makes exactly one request win; the loser returns ``invalid_grant`` and its
    access-token insert is rolled back with the request transaction.
    """
    result = await db.execute(
        update(McpOAuthConnection)
        .where(
            McpOAuthConnection.id == connection_id,
            McpOAuthConnection.client_id == client_id,
            McpOAuthConnection.refresh_token_hash == old_hash,
            McpOAuthConnection.revoked_at.is_(None),
            McpOAuthConnection.refresh_expires_at > now,
        )
        .values(
            refresh_token_hash=new_hash,
            refresh_expires_at=now + timedelta(seconds=REFRESH_TTL_SECONDS),
            last_used_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    return (result.rowcount or 0) == 1


@router.post("/api/v1/mcp/oauth/token")
async def token_endpoint(request: Request, db: AsyncSession = Depends(get_db)):
    form = await request.form()
    client, error = await _authenticate_client(request, db, form)
    if error is not None:
        return error
    assert client is not None
    grant_type = str(form.get("grant_type") or "")
    now = datetime.now(timezone.utc)
    if grant_type == "authorization_code":
        code_raw = str(form.get("code") or "")
        redirect_uri = str(form.get("redirect_uri") or "")
        verifier = str(form.get("code_verifier") or "")
        if not code_raw or not redirect_uri or not verifier:
            return _oauth_error(
                "invalid_request",
                "code, redirect_uri and code_verifier are required.",
            )
        code = (
            await db.execute(
                select(McpOAuthCode).where(McpOAuthCode.code_hash == _hash(code_raw))
            )
        ).scalar_one_or_none()
        if (
            code is None
            or code.client_id != client.client_id
            or code.redirect_uri != redirect_uri
            or code.used_at is not None
            or _utc(code.expires_at) <= now
        ):
            return _oauth_error("invalid_grant", "Invalid or expired authorization code.")
        if not _PKCE_VERIFIER_RE.fullmatch(verifier) or not hmac.compare_digest(
            _pkce_s256(verifier), code.code_challenge
        ):
            return _oauth_error("invalid_grant", "Invalid code_verifier.")
        access = await check_mcp_access(db, code.tenant_id)
        if not access.allowed:
            return _oauth_plan_error(access)
        consumed = await db.execute(
            update(McpOAuthCode)
            .where(McpOAuthCode.id == code.id, McpOAuthCode.used_at.is_(None))
            .values(used_at=now)
        )
        if consumed.rowcount != 1:
            await db.rollback()
            return _oauth_error("invalid_grant", "Authorization code was already used.")
        connection_id, access_raw, refresh_raw = await _issue_tokens(
            db,
            client_id=client.client_id,
            tenant_id=code.tenant_id,
            user_id=code.user_id,
            scopes=code.scopes,
            resource=code.resource,
            channel_scope=code.channel_scope,
            now=now,
        )
        await db.commit()
        return _token_response(access_raw, refresh_raw, code.scopes)

    if grant_type == "refresh_token":
        refresh_raw = str(form.get("refresh_token") or "")
        if not refresh_raw:
            return _oauth_error("invalid_request", "refresh_token is required.")
        connection = (
            await db.execute(
                select(McpOAuthConnection).where(
                    McpOAuthConnection.refresh_token_hash == _hash(refresh_raw)
                )
            )
        ).scalar_one_or_none()
        if (
            connection is None
            or connection.client_id != client.client_id
            or connection.revoked_at is not None
            or _utc(connection.refresh_expires_at) <= now
        ):
            return _oauth_error("invalid_grant", "Invalid or expired refresh token.")
        access = await check_mcp_access(db, connection.tenant_id)
        if not access.allowed:
            return _oauth_plan_error(access)
        new_refresh = _new_token(REFRESH_TOKEN_PREFIX, 40)
        rotated = await _cas_rotate_refresh_token(
            db,
            connection_id=connection.id,
            client_id=client.client_id,
            old_hash=connection.refresh_token_hash,
            new_hash=_hash(new_refresh),
            now=now,
        )
        if not rotated:
            await db.rollback()
            return _oauth_error(
                "invalid_grant", "Invalid or expired refresh token."
            )
        _, access_raw, _ = await _issue_tokens(
            db,
            client_id=connection.client_id,
            tenant_id=connection.tenant_id,
            user_id=connection.user_id,
            scopes=connection.scopes,
            resource=connection.resource,
            connection_id=connection.id,
            refresh_raw=new_refresh,
            now=now,
        )
        await db.commit()
        return _token_response(access_raw, new_refresh, connection.scopes)

    return _oauth_error("unsupported_grant_type", "Unsupported grant_type.")


@router.post("/api/v1/mcp/oauth/revoke")
async def revoke_endpoint(request: Request, db: AsyncSession = Depends(get_db)):
    """RFC 7009 revocation: invalid tokens still return 200."""
    form = await request.form()
    raw = str(form.get("token") or "")
    client, error = await _authenticate_client(request, db, form)
    if error is not None:
        return error
    assert client is not None
    if not raw:
        return JSONResponse({})
    now = datetime.now(timezone.utc)
    token_hash = _hash(raw)
    access = (
        await db.execute(
            select(McpOAuthAccessToken).where(
                McpOAuthAccessToken.token_hash == token_hash
            )
        )
    ).scalar_one_or_none()
    if access is not None and access.client_id == client.client_id:
        if access.revoked_at is None:
            access.revoked_at = now
            await db.commit()
        return JSONResponse({})
    connection = (
        await db.execute(
            select(McpOAuthConnection).where(
                McpOAuthConnection.refresh_token_hash == token_hash
            )
        )
    ).scalar_one_or_none()
    if connection is not None and connection.client_id == client.client_id:
        if connection.revoked_at is None:
            connection.revoked_at = now
            await db.execute(
                update(McpOAuthAccessToken)
                .where(
                    McpOAuthAccessToken.connection_id == connection.id,
                    McpOAuthAccessToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            await db.commit()
    return JSONResponse({})


# ── Browser connection management (cookie + CSRF via normal APIs) ───────────


@router.get("/api/v1/mcp/oauth/connections")
async def list_connections(
    ctx: TenantContext = Depends(require_owner()),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(McpOAuthConnection, McpOAuthClient.client_name)
            .outerjoin(
                McpOAuthClient,
                McpOAuthClient.client_id == McpOAuthConnection.client_id,
            )
            .where(
                McpOAuthConnection.tenant_id == ctx.tenant_id,
                McpOAuthConnection.revoked_at.is_(None),
                McpOAuthConnection.refresh_expires_at > datetime.now(timezone.utc),
            )
            .order_by(McpOAuthConnection.created_at.desc())
            .limit(100)
        )
    ).all()
    return [
        {
            "id": row.id,
            "client_id": row.client_id,
            "client_name": client_name or row.client_id,
            "scopes": row.scopes.split(),
            "channel_scope": sorted(parse_auth_channel_scope(row.channel_scope) or ()),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "last_used_at": (
                row.last_used_at.isoformat() if row.last_used_at else None
            ),
            "expires_at": (
                row.refresh_expires_at.isoformat()
                if row.refresh_expires_at
                else None
            ),
        }
        for row, client_name in rows
    ]


@router.delete("/api/v1/mcp/oauth/connections/{connection_id}", status_code=204)
async def revoke_connection(
    connection_id: str,
    ctx: TenantContext = Depends(require_owner()),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(McpOAuthConnection).where(
                McpOAuthConnection.id == connection_id,
                McpOAuthConnection.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return Response(status_code=404)
    if row.revoked_at is None:
        now = datetime.now(timezone.utc)
        row.revoked_at = now
        await db.execute(
            update(McpOAuthAccessToken)
            .where(
                McpOAuthAccessToken.connection_id == row.id,
                McpOAuthAccessToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await db.commit()
    return Response(status_code=204)


# ── Public documentation page ───────────────────────────────────────────────


_DOCS_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sayvors MCP Connector — Documentation</title>
<style>
  body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; line-height: 1.55; color: #14101F; margin: 0; background: #fff; }
  main { max-width: 820px; margin: 0 auto; padding: 40px 20px 64px; }
  h1 { font-size: 28px; margin-bottom: 4px; }
  h2 { font-size: 18px; margin-top: 32px; border-top: 1px solid #eee; padding-top: 20px; }
  code { background: #f4f2f7; padding: 2px 5px; border-radius: 4px; font-size: 0.92em; }
  pre { background: #f4f2f7; padding: 12px; border-radius: 8px; overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; font-size: 14px; }
  th, td { text-align: left; border-bottom: 1px solid #eee; padding: 7px 8px; vertical-align: top; }
  .muted { color: #6b6578; }
</style>
</head>
<body>
<main>
  <h1>Sayvors MCP Connector</h1>
  <p class="muted">Scoped access for AI assistants (Meta Muse, ChatGPT, Claude, Gemini, Alexa+) to one Sayvors workspace.</p>

  <h2>Endpoint</h2>
  <p><code>POST __RESOURCE__</code> — remote MCP over Streamable HTTP (JSON responses, stateless).</p>

  <h2>Authentication</h2>
  <p><strong>OAuth 2.1 (recommended, account linking):</strong> clients discover it automatically from
  <code>WWW-Authenticate: Bearer resource_metadata="__BASE__/.well-known/oauth-protected-resource/api/v1/mcp"</code>.
  Protected resource metadata lives at <code>/.well-known/oauth-protected-resource</code> and
  <code>/.well-known/oauth-protected-resource/api/v1/mcp</code>; authorization server metadata at
  <code>/.well-known/oauth-authorization-server</code>. Dynamic client registration, Authorization Code + PKCE
  (S256), rotating refresh tokens and RFC 7009 revocation are supported. Advertised scopes are
  <code>sayvors:read</code> (read-only), <code>sayvors:draft</code> (prepare drafts/approval
  requests), <code>sayvors:write</code> (routine ticket writes) and <code>sayvors:publish</code>
  (create publish/send/moderation requests that execute only after a human approves in Sayvors).</p>
  <p><strong>Personal access token (custom connectors / CLI):</strong> the workspace owner creates one in Sayvors under
  Settings → Connections and sends <code>Authorization: Bearer svm_...</code>. Only the workspace owner can manage
  MCP connections or approve OAuth consent. MCP is included on all active plans (Free Trial, Starter, Pro, Growth,
  Enterprise/custom/promo); access pauses when the plan expires or the free trial ends and resumes after renewal.
  AI-backed tools spend the workspace's Sayvors AI credits; the connector brings its own AI model tokens.</p>
  Token creation and the OAuth consent screen can optionally restrict the credential to selected
  locations/channels (<code>channel_scope</code>); omitted/empty means all locations. Restricted
  credentials only see/act on those branches across tools, resources, approvals and execution.</p>
  <p>Machine-readable overview for AI clients: <a href="__API__/llms.txt"><code>__API__/llms.txt</code></a>.</p>

  <h2>Permissions vs Workspace Auto Pilot</h2>
  <p>Settings → Connections has two different checkbox groups:</p>
  <ul>
    <li><strong>Workspace MCP Auto Pilot</strong> (top list of 10 feature checkboxes plus Turn on all / Turn off all):
    a workspace-wide policy that chooses which action areas may run without manual approval for every connection.
    Turn on all = Auto Pilot ON; Turn off all = Auto Pilot OFF. Partial selections auto-run only checked areas.</li>
    <li><strong>Permissions for this new connection</strong> (lower checkboxes in the create form): the scopes
    granted to that one new token. Read-only is always included; drafts, ticket actions and publish requests
    are optional. The shortcut <em>Grant all permissions + turn on Auto Pilot</em> selects all scopes for the
    new token and turns on every Workspace Auto Pilot area.</li>
  </ul>

  <h2>Prompts, resources and skills</h2>
  <p>MCP <code>prompts/list</code> exposes guided workflows; <code>resources/list</code> and
  <code>resources/templates/list</code> expose tenant-scoped context; skills are reachable at
  <code>sayvors://skills</code> and <code>sayvors://skills/{slug}</code>.</p>
  <h3>Prompts</h3>
  <ul>__PROMPTS__</ul>
  <h3>MCP Apps widgets</h3>
  <p>Hosts that support MCP Apps (<code>io.modelcontextprotocol/ui</code>) render inline interactive HTML
  widgets from <code>ui://sayvors/...</code> resources for <code>sayvors_today_brief</code>,
  <code>sayvors_local_rank_latest</code>, <code>sayvors_reviews_summary</code> and
  <code>sayvors_get_report</code>. The tool's <code>content</code> text stays the same Markdown for the model
  and for clients without MCP Apps support; <code>structuredContent</code> feeds the card.</p>
  <p><strong>Visual charts:</strong> <code>sayvors_create_chart</code> renders a deterministic PNG chart
  server-side from curated datasets or bounded ad-hoc data and returns it as an MCP image content block
  alongside Markdown/table fallback, dashboard link and a short-lived signed URL. Clients should call it
  automatically for trends, comparisons and distributions without asking the user to request a chart.</p>
  <h3>Resources</h3>
  <ul>__RESOURCES__</ul>
  <h3>Skills</h3>
  <ul>__SKILLS__</ul>

  <h2>One-click setup guides</h2>
  __SETUP__

  <h2>Tools (read, draft, write and publish requests)</h2>
  <table>
    <tr><th>Tool</th><th>Purpose</th><th>Class</th></tr>
    <tr><td><code>sayvors_business_facts</code></td><td>Business profile, hours, contact, services, locations, team/owner</td><td>Read</td></tr>
    <tr><td><code>sayvors_business_overview</code></td><td>All-time + recent review totals, rating, replies, locations, open/overdue tickets</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_integrations</code></td><td>Connected channels, Meta connections/assets, Foodics status</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_locations</code></td><td>Google locations with ids, status, Foodics branch mapping and connected channels</td><td>Read</td></tr>
    <tr><td><code>sayvors_get_location_context</code></td><td>One branch: facts, verification, channels, Foodics, services, automation, themes</td><td>Read</td></tr>
    <tr><td><code>sayvors_location_health</code></td><td>Per-branch verification, sync/poll freshness, cached Google pending/rejected edits and failed posts</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_services</code></td><td>Declared services (id, category, offered, source, description) plus optional Google catalogue suggestions</td><td>Read</td></tr>
    <tr><td><code>sayvors_today_brief</code></td><td>Daily attention brief: reviews, approvals, tickets, inbox, failed sends, alerts</td><td>Read</td></tr>
    <tr><td><code>sayvors_create_chart</code></td><td>Render a professional Sayvors chart PNG (line, bar, area, scatter, pie/donut, heatmap, KPI) from curated datasets or ad-hoc data</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_alerts</code></td><td>Recent workspace notifications/alerts</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_team</code></td><td>Team members, roles, status and branch overrides</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_automations</code></td><td>Per-channel auto-reply/autopilot settings (read-only)</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_reviews</code></td><td>Google reviews with location/rating/reply/sentiment/topic/text filters and cursor</td><td>Read</td></tr>
    <tr><td><code>sayvors_get_review</code></td><td>One review in full: text, meaning, reply status, linked review ticket</td><td>Read</td></tr>
    <tr><td><code>sayvors_reviews_summary</code></td><td>Review volume, rating, reply rate, sentiment, topics vs prior period</td><td>Read</td></tr>
    <tr><td><code>sayvors_review_topics</code></td><td>Recurring topics/problems with sentiment, trend and examples</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_review_replies</code></td><td>Review reply approval/history queue with draft and errors</td><td>Read</td></tr>
    <tr><td><code>sayvors_review_growth</code></td><td>Review-request funnel by channel, trigger and location plus campaigns</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_review_requests</code></td><td>Recent review-request sends, status, attribution and errors</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_review_issues</code></td><td>Classified review complaints/tickets, priority, handoff state</td><td>Read</td></tr>
    <tr><td><code>sayvors_inbox_summary</code></td><td>Messaging volume, response health, unanswered, comments, mentions, leads</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_conversations</code></td><td>Inbox threads with unread, mode, assignment and preview</td><td>Read</td></tr>
    <tr><td><code>sayvors_get_conversation</code></td><td>One thread: recent messages, summary, lead/ticket, reply-window state</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_leads</code></td><td>Leads pipeline with ticket identity, stage, priority and next action</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_message_templates</code></td><td>WhatsApp templates with status, variables and preview</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_tickets</code></td><td>Support tickets with severity, SLA, channel, overdue and cursor filters</td><td>Read</td></tr>
    <tr><td><code>sayvors_get_ticket</code></td><td>One support ticket in full: body, SLA, timeline, resolution note</td><td>Read</td></tr>
    <tr><td><code>sayvors_social_overview</code></td><td>Social/messaging accounts: followers, volume, comments, mentions, leads</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_posts</code></td><td>Google posts (stored) or Instagram/Facebook posts (cached read); X excluded</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_comments</code></td><td>Stored IG/FB comments: sentiment, decision, moderation state</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_mentions</code></td><td>Stored X mentions with decision, action status and draft</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_performance</code></td><td>Google performance impressions/clicks/calls/directions + search keywords</td><td>Read</td></tr>
    <tr><td><code>sayvors_compare_benchmark</code></td><td>Own locations vs saved competitor bench from stored snapshots</td><td>Read</td></tr>
    <tr><td><code>sayvors_ai_visibility</code></td><td>Grounded public-web AI-visibility research overview (not direct chatbot measurement)</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_reports</code></td><td>Archived monthly location/portfolio reports with month/location filters</td><td>Read</td></tr>
    <tr><td><code>sayvors_get_report</code></td><td>One stored monthly report snapshot summary and next steps</td><td>Read</td></tr>
    <tr><td><code>sayvors_foodics_summary</code></td><td>Foodics orders/revenue, live queue, top items, peak hours</td><td>Read</td></tr>
    <tr><td><code>sayvors_foodics_menu</code></td><td>Synced Foodics menu/products with price and availability</td><td>Read</td></tr>
    <tr><td><code>sayvors_foodics_branches</code></td><td>Foodics branches and their Sayvors location mappings</td><td>Read</td></tr>
    <tr><td><code>sayvors_order_lookup</code></td><td>One cached Foodics order by id/reference/number (no customer identity)</td><td>Read</td></tr>
    <tr><td><code>sayvors_order_context</code></td><td>Bounded candidate orders around a review, ticket, contact or branch</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_status</code></td><td>Sayvors Guard monitoring status, open changes, last error and 7-day performance</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_performance_history</code></td><td>Persisted daily Google performance trend (map/search views, calls, clicks, directions) for one location or all</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_guard_changes</code></td><td>Field-level Google Business Profile change history with restore eligibility</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_brand_status</code></td><td>Brand Protection profile, domains, official branches, alert counts and scan schedule</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_brand_profile</code></td><td>Full editable Brand Protection profile: domains, countries, keywords, scan settings and official branches</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_brand_alerts</code></td><td>Brand Protection fake-listing, unauthorized-edit, lookalike and impersonation alerts</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_brand_scans</code></td><td>Recent Brand Protection scan history with queries, candidates, website checks and errors</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_brand_scan</code></td><td>One Brand Protection scan with full alert evidence and changes</td><td>Read</td></tr>
    <tr><td><code>sayvors_guard_alert_report_guide</code></td><td>Copy-ready Google Business Redressal complaint guide for one listing or edit alert</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_profile</code></td><td>Live Google Business Profile fields for one owned location</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_attributes</code></td><td>Live attribute values, edit status and available attribute metadata</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_verification</code></td><td>Live Voice of Merchant state, verification requests and optional eligible methods</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_pending_edits</code></td><td>Live Google edit lifecycle (pending/accepted/rejected) plus consumer values</td><td>Read</td></tr>
    <tr><td><code>sayvors_search_google_categories</code></td><td>Search Google's business category catalog by display name</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_google_media</code></td><td>Live gallery media items (resource name, category, format, created)</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_google_action_links</code></td><td>Live Google place-action links (order/reserve/book/shop) for one location</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_google_action_types</code></td><td>Available Google place-action types for a location or region</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_google_posts_live</code></td><td>Live Google localPosts for one location (newest first)</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_performance_live</code></td><td>Live trailing-window Google performance totals for one location</td><td>Read</td></tr>
    <tr><td><code>sayvors_google_service_items</code></td><td>Live Google serviceItems published for one location</td><td>Read</td></tr>
    <tr><td><code>sayvors_competitor_report</code></td><td>Saved Google Places competitor peers, provenance, medians and deltas</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_competitor_changes</code></td><td>Stored competitor field changes detected on approved Places refreshes</td><td>Read</td></tr>
    <tr><td><code>sayvors_local_rank_latest</code></td><td>Latest stored local geo-grid rank scan with average rank, shares and compact grid</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_local_rank_runs</code></td><td>Recent local rank-grid runs for a location or workspace with filters</td><td>Read</td></tr>
    <tr><td><code>sayvors_list_ai_visibility_runs</code></td><td>Stored AI-visibility research runs for a location with status filters</td><td>Read</td></tr>
    <tr><td><code>sayvors_get_ai_visibility_run</code></td><td>One AI-visibility run: answer, claims, competitor mentions, sources, coverage and actions</td><td>Read</td></tr>
    <tr><td><code>sayvors_draft_review_reply</code></td><td>Draft an AI review reply into the existing Outbox (no posting)</td><td>Draft</td></tr>
    <tr><td><code>sayvors_draft_dm_reply</code></td><td>Draft an inbox conversation reply into the approval queue</td><td>Draft</td></tr>
    <tr><td><code>sayvors_draft_comment_reply</code></td><td>Draft a stored IG/FB comment reply for approval</td><td>Draft</td></tr>
    <tr><td><code>sayvors_draft_mention_reply</code></td><td>Draft a &lt;=280 char X mention reply for approval</td><td>Draft</td></tr>
    <tr><td><code>sayvors_draft_review_request</code></td><td>Draft a compliant review request with the public review link</td><td>Draft</td></tr>
    <tr><td><code>sayvors_draft_content_calendar</code></td><td>Draft a dated multi-channel content calendar for approval</td><td>Draft</td></tr>
    <tr><td><code>sayvors_draft_campaign_pack</code></td><td>Draft GBP/IG/FB/reel/WhatsApp/email campaign copy for approval</td><td>Draft</td></tr>
    <tr><td><code>sayvors_open_ticket</code></td><td>Open a support ticket (idempotent by source ref)</td><td>Write</td></tr>
    <tr><td><code>sayvors_assign_ticket</code></td><td>Assign/acknowledge a ticket to a workspace member</td><td>Write</td></tr>
    <tr><td><code>sayvors_resolve_ticket</code></td><td>Resolve a ticket with a bounded note</td><td>Write</td></tr>
    <tr><td><code>sayvors_cancel_draft</code></td><td>Cancel one pending draft/action request</td><td>Write</td></tr>
    <tr><td><code>sayvors_monitor_location</code></td><td>Enable or pause Sayvors Guard monitoring for a Google location</td><td>Write</td></tr>
    <tr><td><code>sayvors_check_guard_now</code></td><td>Run one live Guard check now (30 per workspace/hour)</td><td>Write</td></tr>
    <tr><td><code>sayvors_acknowledge_guard_changes</code></td><td>Acknowledge Guard changes while keeping history and restore eligibility</td><td>Write</td></tr>
    <tr><td><code>sayvors_run_guard_brand_scan</code></td><td>Run one manual Brand Protection scan now (Google + web; 10 per workspace/hour)</td><td>Write</td></tr>
    <tr><td><code>sayvors_update_guard_alert_status</code></td><td>Mark one Brand Protection alert reported, resolved or ignored</td><td>Write</td></tr>
    <tr><td><code>sayvors_whitelist_guard_alert</code></td><td>Mark one Brand Protection alert as an official branch or approved partner website</td><td>Write</td></tr>
    <tr><td><code>sayvors_update_guard_brand_profile</code></td><td>Update Brand Protection profile: name, domains, countries, scan settings, website-scan toggle</td><td>Write</td></tr>
    <tr><td><code>sayvors_add_guard_brand_keyword</code></td><td>Add an extra Brand Protection search alias/keyword</td><td>Write</td></tr>
    <tr><td><code>sayvors_remove_guard_brand_keyword</code></td><td>Remove an extra Brand Protection search alias/keyword</td><td>Write</td></tr>
    <tr><td><code>sayvors_request_review_reply_publish</code></td><td>Request approval to publish a pending Google review reply</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_comment_reply_publish</code></td><td>Request approval to post an IG/FB comment reply</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_comment_moderation</code></td><td>Request approval to hide/delete an IG/FB comment for spam/abuse</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_mention_reply_publish</code></td><td>Request approval to post an X mention reply</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_dm_reply_publish</code></td><td>Request approval to send a DM reply</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_post_publish</code></td><td>Request approval to publish a Google/Instagram/Facebook post</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_review_request_send</code></td><td>Request approval to send one compliant review request</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_trigger_report</code></td><td>Request approval to generate one archived monthly report</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_hours_update</code></td><td>Request approval to change a Google location's working hours (pending on Google reported)</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_location_details_update</code></td><td>Request approval to update Google location details, categories, attributes or opening date</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_services_update</code></td><td>Request approval to replace declared services and push Google serviceItems (pending on Google reported)</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_guard_restore</code></td><td>Request approval to restore previous Google Business Profile values for selected Guard changes</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_media_add</code></td><td>Request approval to fetch an image URL and add it to the Google gallery</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_media_delete</code></td><td>Request approval to permanently delete one Google gallery media item</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_post_update</code></td><td>Request approval to edit a Google post already live on Google</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_post_delete</code></td><td>Request approval to delete a Google post live on Google</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_competitor_refresh</code></td><td>Request approval for a paid Google Places refresh of nearby competitor peers</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_review_reply_edit</code></td><td>Request approval to edit and publish a Google review reply</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_review_reply_delete</code></td><td>Request approval to delete a posted Google review reply</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_batch_review_replies</code></td><td>Request approval to publish up to 10 pending review replies for one location</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_action_link_create</code></td><td>Request approval to add a Google place-action link</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_action_link_update</code></td><td>Request approval to update a Google place-action link</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_action_link_delete</code></td><td>Request approval to delete a Google place-action link</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_google_open_override</code></td><td>Request approval to temporarily/permanently close or reopen a Google location</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_local_rank_scan</code></td><td>Request approval to run a paid local geo-grid rank scan (monthly cap enforced)</td><td>Publish request</td></tr>
    <tr><td><code>sayvors_request_ai_visibility_scan</code></td><td>Request approval to queue an AI-visibility research scan (credits/quota enforced)</td><td>Publish request</td></tr>
  </table>
  <p>No publish/send tool sends directly from an MCP call: <code>sayvors:draft</code> tools prepare drafts only,
  <code>sayvors:write</code> tools make routine internal ticket changes, and <code>sayvors:publish</code> tools create
  approval requests that execute only after a logged-in Sayvors user with the matching permission approves in the web UI.
  Responses are compact Markdown for model consumption. Data is strictly
  tenant-scoped by the authenticated credential, never by a tool argument. Every tool call is audit-logged and
  rate-limited per credential.</p>

  <h2>Transport &amp; errors</h2>
  <p>Standard MCP JSON-RPC 2.0 messages (initialize, tools/list, tools/call). Tool validation errors return MCP tool
  error results; missing/expired/revoked credentials return HTTP 401. Limits: tool row limits 1–100; summary windows
  1–365 days.</p>

  <h2>Privacy, terms &amp; support</h2>
  <p>Tools expose only the minimum data needed for the asked question. Disconnect a client at any time in Sayvors
  Settings → Connections; revoking makes its tokens invalid immediately. See
  <a href="https://www.sayvors.com/privacy">Privacy Policy</a> and
  <a href="https://www.sayvors.com/terms">Terms of Service</a>.</p>
</main>
</body>
</html>"""


@router.get("/api/v1/mcp/docs", response_class=HTMLResponse)
async def mcp_docs(request: Request):
    from .public_content import (
        docs_prompt_items_html,
        docs_resource_items_html,
        docs_setup_sections_html,
        docs_skill_items_html,
    )

    base = _base(request)
    html = _DOCS_HTML.replace("__RESOURCE__", resource_url(base)).replace(
        "__BASE__", base
    ).replace("__API__", base)
    html = (
        html.replace("__PROMPTS__", docs_prompt_items_html())
        .replace("__RESOURCES__", docs_resource_items_html())
        .replace("__SKILLS__", docs_skill_items_html())
        .replace("__SETUP__", docs_setup_sections_html(base))
    )
    return HTMLResponse(html, headers={"Cache-Control": "public, max-age=300"})


@router.get("/llms.txt", response_class=PlainTextResponse)
@router.get("/api/v1/mcp/llms.txt", response_class=PlainTextResponse)
async def mcp_llms_txt(request: Request):
    """Public llms.txt overview for AI clients and directory reviewers."""
    from .public_content import build_llms_txt

    return PlainTextResponse(
        build_llms_txt(_base(request)),
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300"},
    )
