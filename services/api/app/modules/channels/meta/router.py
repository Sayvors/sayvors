"""Meta connections API: connect, callback, assets, validate, disconnect."""
import asyncio
import hashlib
import hmac
import logging
import re
import time
from urllib.parse import quote, urlparse

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from ....config import settings
from ....core.pinned_http import (
    UnsafeUrlError,
    assert_public_http_url,
    fetch_pinned_status,
    open_pinned_stream,
)
from ....core.upstream_errors import upstream_http_error
from ....core.deps import get_current_user, get_db
from ....modules.team.context import TenantContext, require_perm, tenant_id_of
from ...auth.rate_limit import rate_limit
from ...users.models import User
from . import oauth as _oauth
from . import service as _service
from .providers.base import MetaAPIError, meta_object_missing
from .schemas import (
    FacebookCommentActionOut,
    FacebookCommentHideIn,
    FacebookCommentReplyIn,
    FacebookCommentsOut,
    FacebookPostOut,
    FacebookPostsOut,
    FacebookProfileOut,
    FacebookPublishIn,
    FacebookPublishOut,
    FacebookScheduledOut,
    FacebookScheduledPostOut,
    FacebookStoredCommentOut,
    InstagramAudienceOut,
    InstagramCommentActionOut,
    InstagramCommentHideIn,
    InstagramAutomationIn,
    InstagramCommentReplyIn,
    InstagramCommentsOut,
    InstagramCaptionOut,
    InstagramCaptionSuggestIn,
    InstagramDemographics,
    InstagramLocationOut,
    InstagramLocationsOut,
    InstagramMediaInsightsOut,
    InstagramPerson,
    InstagramPostOut,
    InstagramPostsOut,
    InstagramProfileOut,
    InstagramPublishIn,
    InstagramPublishingLimitOut,
    InstagramPublishOut,
    InstagramStoriesOut,
    InstagramStoredCommentOut,
    MetaAssetListResponse,
    MetaAssetOut,
    MetaAssetSelect,
    MetaConnectionListResponse,
    MetaConnectionOut,
    MetaRegisterNumberRequest,
    MetaRequestCodeRequest,
    MetaTwoStepPinRequest,
    MetaValidateResponse,
    MetaVerifyCodeRequest,
    MetaWhatsAppSession,
    WhatsAppProfileOut,
    WhatsAppProfileUpdate,
    WhatsAppUsageOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/meta", tags=["meta"])

_SAFE_NEXT = re.compile(r"/[A-Za-z0-9\-/_]*")


# ── Facebook video proxy ───────────────────────────────────────────────────
# Facebook's CDN refuses cross-origin playback: the browser loads the poster,
# starts the first range request, then dies on the signed URL's Referer check.
# So a Page video could never be watched inside the app. The player asks for a
# short-lived capability URL and streams the bytes through this API instead —
# a hop the browser never refuses.

# Meta-owned hosts only. This is a proxy for Facebook videos, never an open
# relay, and the allowlist is half the SSRF answer (the DNS pinning and
# per-hop re-validation in open_pinned_stream are the other half).
_VIDEO_HOST_SUFFIXES = (
    ".fbcdn.net",
    ".fbcdn.co",
    ".fbsbx.com",
    ".facebook.com",
    ".facebook.net",
    ".fb.me",
)
# Longer than any in-app watch session, short enough that a leaked link stops
# mattering by tomorrow.
_VIDEO_URL_TTL_SECONDS = 3_600
# Per-read timeout on the pinned socket, not a total: a long video is many
# reads, and each of them has this long to deliver the next chunk.
_VIDEO_TIMEOUT_SECONDS = 30.0
# Cap on a single proxied file. The bytes are relayed, never buffered, so this
# is not a memory bound — it is the egress bound that stops one authenticated
# session from pulling a gigabyte through our server.
_VIDEO_MAX_BYTES = 512 * 1024 * 1024
# Meta's edge refuses the default python-httpx agent before it looks at the
# signature, so the fetch is made the way a browser would make it.
_VIDEO_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
# Header names worth passing through to the player. `content-encoding` is
# included because httpcore relays compressed bytes as they are — dropping it
# while keeping content-length would hand the browser a body it cannot read.
_VIDEO_PASSTHROUGH_HEADERS = (
    "content-type",
    "content-length",
    "content-range",
    "content-encoding",
    "accept-ranges",
    "etag",
    "last-modified",
    "cache-control",
)


def _video_capability_key() -> bytes:
    """Key material for video capability URLs.

    Derived from JWT_SECRET behind a domain separator rather than a new env
    var: this only ever unlocks one hour of *public* Facebook video, and a
    secret operators must remember to set is one that silently breaks
    playback everywhere it is missing. Rotating JWT_SECRET invalidates
    in-flight links for at most the TTL, which is an hour.
    """
    return hashlib.sha256(
        f"{settings.JWT_SECRET}|facebook-video-proxy".encode()
    ).digest()


def _sign_video_url(url: str, exp: int) -> str:
    """HMAC over the exact target URL and its expiry — both are then pinned."""
    return hmac.new(_video_capability_key(), f"{exp}\n{url}".encode(), hashlib.sha256).hexdigest()


def _assert_video_url(url: str) -> str:
    """Validate a URL for proxying: Meta host allowlist, then the SSRF guard.

    Raises UnsafeUrlError (ValueError) — callers translate it to an HTTP
    status, because a redirect hop landing off-allowlist is an upstream
    problem (502), not the caller's mistake (400).
    """
    candidate = (url or "").strip()
    host = (urlparse(candidate).hostname or "").lower()
    if not any(host.endswith(suffix) for suffix in _VIDEO_HOST_SUFFIXES):
        raise UnsafeUrlError(f"host {host!r} is not a Meta media host")
    return assert_public_http_url(candidate)


def _remember_pin(asset, pin: str | None) -> None:
    """Persist the tenant's 2-step PIN (encrypted) on the number asset.

    The PIN is per phone number in Meta's model, and re-registering is only
    allowed for 14 days — so it has to survive a page reload. Fernet at rest,
    same scheme as the access token. Never returned by any endpoint.
    """
    if not pin:
        return
    from .credentials import encrypt_credential

    meta = dict(getattr(asset, "asset_metadata", None) or {})
    meta["pin_encrypted"] = encrypt_credential(pin)
    asset.asset_metadata = meta


def discovered_has_number(discovered) -> bool:
    return any(getattr(d, "asset_type", "") == "phone_number" for d in discovered or [])


# Meta's whatsapp_business_profile vertical enum. Anything else is a 400 (#100).
WA_VERTICALS = frozenset({
    "OTHER", "AUTO", "BEAUTY", "APPAREL", "EDU", "ENTERTAIN", "EVENT_PLAN",
    "FINANCE", "GROCERY", "GOVT", "HOTEL", "HEALTH", "NONPROFIT",
    "PROF_SERVICES", "RETAIL", "TRAVEL", "RESTAURANT", "ALCOHOL",
    "ONLINE_GAMBLING", "PHYSICAL_GAMBLING", "OTC_DRUGS",
})
_VERTICAL_ALIASES = {
    "SERVICES": "PROF_SERVICES", "REAL_ESTATE": "OTHER", "REALTY": "OTHER",
    "MEDICAL": "HEALTH", "SCHOOL": "EDU", "AUTOMOTIVE": "AUTO",
    "RESTAURANTS": "RESTAURANT", "RETAILS": "RETAIL",
}


def _normalize_vertical(value: str) -> str:
    """Map legacy label-style values (\"Restaurant\") to Meta's enum."""
    v = value.strip().upper().replace(" ", "_").replace("-", "_")
    if v in WA_VERTICALS:
        return v
    if v in _VERTICAL_ALIASES:
        return _VERTICAL_ALIASES[v]
    raise HTTPException(
        status_code=400,
        detail=f"Invalid category '{value}' — allowed: {', '.join(sorted(WA_VERTICALS))}",
    )


def _persist_profile(asset, data: dict) -> str:
    """Store the profile snapshot on the number asset (DB copy).

    A NEW dict must be assigned — SQLAlchemy only detects JSON-column
    changes on reassignment. Merging keeps siblings like pin_encrypted.
    """
    from datetime import datetime, timezone

    synced_at = datetime.now(timezone.utc).isoformat()
    asset.asset_metadata = {
        **(asset.asset_metadata or {}),
        "business_profile": data,
        "business_profile_synced_at": synced_at,
    }
    return synced_at


def _profile_out(
    data: dict, synced_at: str | None = None, stale: bool = False
) -> WhatsAppProfileOut:
    return WhatsAppProfileOut(
        about=data.get("about"),
        address=data.get("address"),
        description=data.get("description"),
        email=data.get("email"),
        websites=data.get("websites") or [],
        vertical=data.get("vertical"),
        profile_picture_url=data.get("profile_picture_url"),
        synced_at=synced_at,
        stale=stale,
    )


def _conn_out(c) -> MetaConnectionOut:
    from .token_rotation import token_health

    return MetaConnectionOut(
        id=c.id,
        provider=c.provider,
        connection_type=c.connection_type,
        meta_business_id=c.meta_business_id,
        scopes=list(c.scopes or []),
        status=c.status,
        token_expires_at=(
            c.token_expires_at.isoformat() if getattr(c, "token_expires_at", None) else None
        ),
        token_last_rotated_at=(
            c.token_last_rotated_at.isoformat()
            if getattr(c, "token_last_rotated_at", None) else None
        ),
        token_health=token_health(c),
        last_validated_at=c.last_validated_at.isoformat() if c.last_validated_at else None,
        last_successful_api_call_at=c.last_successful_api_call_at.isoformat()
        if c.last_successful_api_call_at
        else None,
        last_webhook_received_at=c.last_webhook_received_at.isoformat()
        if c.last_webhook_received_at
        else None,
        created_at=c.created_at.isoformat(),
    )


def _asset_out(a) -> MetaAssetOut:
    return MetaAssetOut(
        id=a.id,
        provider=a.provider,
        asset_type=a.asset_type,
        external_asset_id=a.external_asset_id,
        parent_asset_id=a.parent_asset_id,
        name=a.name,
        username=a.username,
        phone=a.phone,
        active=bool(a.active),
        status=a.status,
    )


@router.get("/connections", response_model=MetaConnectionListResponse)
async def list_connections(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await _service.list_connections(db, tenant_id_of(user))
    return MetaConnectionListResponse(connections=[_conn_out(c) for c in rows])


@router.post("/{provider}/connect")
async def start_connect(
    provider: str,
    request: Request,
    response: Response,
    next_path: str | None = Query(None, alias="next", max_length=200),
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create an OAuth transaction; return the provider auth entry.

    `next` is the in-app path the browser returns to after the provider
    redirects back. It lets a connect started on an onboarding screen
    resume there instead of the generic channels page. Only same-app paths
    are stored; the callback re-validates before using it.
    """
    if not _connect_enabled(provider):
        raise HTTPException(
            status_code=403,
            detail=f"{provider.title()} connections are paused for now.",
        )
    from ...billing.entitlements import entitlement_403, get_entitlements

    ent = await get_entitlements(tenant_id_of(user), db)
    if not ent.has_feature("social_inbox"):
        raise entitlement_403(
            "WhatsApp and social inbox are not included in your plan.",
            "social_inbox",
        )
    origin = _request_origin(request)
    metadata: dict[str, str] = {}
    if origin:
        metadata["frontend_origin"] = origin
    if next_path and _SAFE_NEXT.fullmatch(next_path):
        metadata["next"] = next_path
    # Bind the state to this browser: only its hash is stored, the nonce is an
    # httpOnly cookie, so a state planted on another browser cannot complete.
    from ..oauth_binding import new_binding, set_binding_cookie

    nonce, browser_hash = new_binding()
    metadata["oauth_binding"] = browser_hash
    try:
        entry = await _service.start_connect(
            db, tenant_id_of(user), provider, metadata or None
        )
    except ValueError:
        raise HTTPException(status_code=404, detail="Unknown Meta provider")
    except MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)
    set_binding_cookie(response, provider, nonce, request)
    return entry


def _connect_enabled(provider: str) -> bool:
    """Whether new OAuth connections are open for this provider.

    Existing connections and their messages are intentionally unaffected:
    these flags gate the Connect entry point, not the provider runtime.
    """
    if provider == "facebook":
        return bool(settings.META_FACEBOOK_CONNECT_ENABLED)
    if provider == "instagram":
        return bool(settings.META_INSTAGRAM_CONNECT_ENABLED)
    if provider == "whatsapp":
        return bool(settings.META_WHATSAPP_CONNECT_ENABLED)
    return True


def _frontend_base(next_path: str | None, origin: str | None = None) -> str:
    """Where the browser that started this flow should land after the OAuth.

    The tenant may browse the app from any origin that proxies the API
    (localhost in dev, a tunnel, the deployed domain) — FRONTEND_URL only
    names one of them, so the connect call records the origin it was made
    from and the callback returns the tenant to THAT origin.
    """
    base_url = (origin or settings.FRONTEND_URL).rstrip("/")
    base = f"{base_url}/dashboard/channels"
    if next_path and _SAFE_NEXT.fullmatch(next_path):
        base = f"{base_url}{next_path}"
    return base


def _request_origin(request: Request) -> str | None:
    """The web origin behind this request, when it looks sane.

    Same-origin POSTs carry Origin; proxied hops carry x-forwarded-host.
    Only a bare scheme://host is ever accepted — no path, query or fragment —
    so a crafted header cannot turn the OAuth return into a redirect
    anywhere but a site root (and only for the tenant's own transaction).
    """
    from urllib.parse import urlsplit

    candidate = request.headers.get("origin")
    if not candidate:
        forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
        if forwarded_host:
            scheme = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip() or "https"
            candidate = f"{scheme}://{forwarded_host}"
    if not candidate:
        return None
    parts = urlsplit(candidate)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    return f"{parts.scheme}://{parts.netloc}"


_FB_SDK_URL = "https://connect.facebook.net/en_US/sdk.js"
# sdk.js is a 12KB bootstrap: it defines a stub window.FB and then loads
# this real 272KB bundle from connect.facebook.net. We proxy the bundle
# too (and rewrite the bootstrap's hardcoded URL to this proxy) so the
# whole SDK loads same-origin — no facebook.net fetch for the core SDK.
_FB_BUNDLE_URL = "https://connect.facebook.net/en_US/bundle/sdk.js/"
_FB_BUNDLE_URL_ESCAPED = _FB_BUNDLE_URL.replace("/", "\\/")
_FB_SDK_TTL_SECONDS = 3600
_sdk_cache: dict = {"body": None, "at": 0.0}
_bundle_cache: dict = {"body": None, "at": 0.0}


async def _fetch_cached_js(url: str, cache: dict) -> str | None:
    """Fetch public Meta JS into the in-memory cache; None on failure."""
    now = time.monotonic()
    if cache["body"] and now - cache["at"] < _FB_SDK_TTL_SECONDS:
        return cache["body"]
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            resp = await http.get(url, headers={"User-Agent": "SayvorsMetaSDKProxy/1.0"})
        if resp.status_code != 200:
            raise ValueError(f"upstream status {resp.status_code}")
        cache.update(body=resp.text, at=now)
        return cache["body"]
    except Exception as e:
        logger.warning("Meta SDK proxy fetch failed: %s", type(e).__name__)
        return None


def _js_response(body: str | None) -> Response:
    if body is None:
        return Response(
            "/* Meta SDK temporarily unavailable */",
            media_type="application/javascript",
            status_code=200,
        )
    return Response(
        body,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/connect-sdk")
async def meta_sdk(request: Request):
    """Same-origin proxy for the Meta JS SDK (ad-blocker mitigation).

    Blockers match the facebook.net domain AND common SDK filenames, so
    this route carries neither. The SDK is public static JS — no auth,
    no tenant data. Cached in memory for an hour; upstream failures
    return an inert stub (never secrets, never the error body) so the
    frontend falls into its retry messaging.

    The bundle URL is rewritten to /connect-sdk-bundle below so the
    browser never has to fetch facebook.net for the core SDK either.
    """
    body = await _fetch_cached_js(_FB_SDK_URL, _sdk_cache)
    if body is not None:
        # No trailing slash — the route is registered without one, and the
        # rewrite replaces the full escaped URL (including its trailing \/).
        #
        # The rewritten URL must be one the BROWSER can reach, not one this
        # server can reach. Behind a proxy (ngrok -> Next /api rewrite -> us)
        # every header points at the hop before us, so prefer the forwarded
        # origin the client actually used. Falling back to `request.url` yields
        # http://localhost:8000, which the tunnel page cannot load — the bundle
        # fails, fbAsyncInit never fires, and Facebook sign-in silently
        # disables itself.
        scheme = (
            request.headers.get("x-forwarded-proto")
            or request.url.scheme
        ).split(",")[0].strip()
        netloc = (
            request.headers.get("x-forwarded-host")
            or request.headers.get("host")
            or request.url.netloc
        ).split(",")[0].strip()
        # An https page can only load an https script, and a loopback API is
        # not reachable from a tunnel anyway — so a forwarded origin wins, but
        # a bare loopback host falls back to http rather than https (we serve no
        # TLS locally, so https://localhost:8000 would be refused).
        if netloc.startswith(("localhost", "127.0.0.1")):
            scheme = "http"
        proxy_base = f"{scheme}://{netloc}/api/v1/meta/connect-sdk-bundle"
        body = body.replace(
            _FB_BUNDLE_URL_ESCAPED, proxy_base.replace("/", "\\/")
        )
    return _js_response(body)


@router.get("/connect-sdk-bundle")
async def meta_sdk_bundle():
    """Same-origin proxy for the real Meta SDK bundle (see /connect-sdk)."""
    body = await _fetch_cached_js(_FB_BUNDLE_URL, _bundle_cache)
    return _js_response(body)


_META_ERROR_CODES = {
    "access_denied", "missing_code", "invalid_state", "token_exchange_failed",
    "unknown_provider", "account_blocked", "server_error", "provider_disabled",
}


def _safe_meta_error(error: str | None) -> str:
    """Echo only known error codes back to the frontend — never raw input
    (an attacker-crafted callback URL must not control the redirect query)."""
    return error if error in _META_ERROR_CODES else "oauth_error"


@router.get("/{provider}/callback")
async def oauth_callback(
    provider: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Provider redirect target (Facebook/Instagram Login flows)."""
    base = _frontend_base(None)
    if provider not in ("facebook", "instagram"):
        return RedirectResponse(f"{base}?meta_error=unknown_provider")
    if error:
        return RedirectResponse(f"{base}?meta_error={_safe_meta_error(error)}")

    txn = await _oauth.consume_transaction(db, state, provider)
    if txn is None and provider in ("facebook", "instagram"):
        # Both Login dialogs share one registered redirect URI (the facebook
        # callback), so an Instagram transaction arrives here with
        # provider="facebook". The transaction row — not the URL — owns the
        # provider; resolve it from the state instead of rejecting it.
        sibling = "instagram" if provider == "facebook" else "facebook"
        txn = await _oauth.consume_transaction(db, state, sibling)
        if txn is not None:
            provider = sibling
            logger.info(
                "Meta OAuth callback provider resolved from state: %s", provider
            )
    if txn is None:
        return RedirectResponse(f"{base}?meta_error=invalid_state")
    tenant_id = txn.tenant_id
    # Return the tenant to the origin their own connect call came from.
    base = _frontend_base(
        (txn.transaction_metadata or {}).get("next"),
        (txn.transaction_metadata or {}).get("frontend_origin"),
    )
    # The state must come back from the browser that started the flow; a
    # planted state would link the victim's account to the attacker's tenant.
    from ..oauth_binding import clear_binding_cookie, matches, read_binding

    if not matches(
        (txn.transaction_metadata or {}).get("oauth_binding"),
        read_binding(request, provider),
    ):
        logger.warning("Meta OAuth state rejected: browser binding mismatch provider=%s", provider)
        resp = RedirectResponse(f"{base}?meta_error=invalid_state")
        clear_binding_cookie(resp, provider, request)
        return resp

    def _redirect(url: str) -> RedirectResponse:
        resp = RedirectResponse(url)
        clear_binding_cookie(resp, provider, request)
        return resp

    if not _connect_enabled(provider):
        return _redirect(f"{base}?meta_error=provider_disabled")
    from ...billing.entitlements import get_entitlements

    ent = await get_entitlements(tenant_id, db)
    if not ent.has_feature("social_inbox"):
        await _oauth.fail_transaction(db, txn.id)
        resp = _redirect(f"{base}?meta_error=plan_required")
        clear_binding_cookie(resp, provider, request)
        return resp

    adapter = _service.get_adapter(provider)
    try:
        credentials = await adapter.exchange_code(
            code or "", settings.META_OAUTH_REDIRECT_URI
        )
    except MetaAPIError as e:
        logger.error("Meta OAuth exchange failed provider=%s: %s", provider, e.status_code)
        await _oauth.fail_transaction(db, txn.id)
        return _redirect(f"{base}?meta_error=token_exchange_failed")

    if provider == "instagram":
        # IG messaging rides the parent Page's token, so the Facebook row
        # holds the working credential. The instagram row is the marker the
        # channels page reads — without it the IG card offers Connect forever.
        conn = await _service.store_connection(
            db, tenant_id, "facebook", credentials
        )
        await _service.store_connection(
            db,
            tenant_id,
            "instagram",
            {
                "access_token": credentials.get("access_token", ""),
                "connection_type": "via_facebook",
                "business_id": credentials.get("business_id"),
            },
            scopes=list(credentials.get("scopes", []) or []),
        )
        return _redirect(f"{base}?meta_connected=facebook&next=instagram_select")

    conn = await _service.store_connection(db, tenant_id, provider, credentials)
    try:
        discovered = await adapter.discover_assets(
            {"access_token": credentials.get("access_token", "")}
        )
        await _service.save_discovered_assets(db, tenant_id, provider, conn, discovered)
    except MetaAPIError as e:
        logger.warning("Meta asset discovery failed provider=%s: %s", provider, e.status_code)
        # Surface the Graph status to the tenant (no secrets) instead of a
        # silent success with zero assets.
        return _redirect(f"{base}?meta_connected={provider}&discovery_error={e.status_code}")
    return _redirect(f"{base}?meta_connected={provider}")


@router.get("/whatsapp/smb-sync-status")
async def smb_sync_status(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Check SMB App Data sync status for a coexistence connection."""
    conn = await _service.get_connection(db, tenant_id_of(user), "whatsapp")
    if conn is None or conn.connection_type != "coexistence":
        raise HTTPException(status_code=404, detail="No coexistence connection")
    meta = conn.connection_metadata or {}
    return {
        "status": meta.get("smb_sync_status", "unknown"),
        "deadline": meta.get("smb_sync_deadline"),
    }


@router.get("/whatsapp/usage", response_model=WhatsAppUsageOut)
async def whatsapp_usage(
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Sayvors messaging quota: outbound messages this calendar month against
    the plan's monthly limit. Deliberately NOT Meta's messaging tier — tenants
    see our quota, never Meta's."""
    from datetime import datetime, timezone

    from sqlalchemy import func, select

    from ..models import Channel, ChannelMessage

    month_start = datetime.now(timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    # Outbound only: inbound customer messages are unbounded and must never
    # spend the quota. Failed sends count — the Graph call was attempted.
    used = (
        await db.execute(
            select(func.count())
            .select_from(ChannelMessage)
            .join(Channel, ChannelMessage.channel_id == Channel.id)
            .where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "whatsapp",
                ChannelMessage.direction == "outbound",
                ChannelMessage.created_at >= month_start,
            )
        )
    ).scalar() or 0
    # DI-provided stub users carry no flushed column default.
    plan = getattr(user, "plan", None) or "free"
    monthly_limit = settings.PLAN_MESSAGE_LIMITS.get(
        plan, settings.PLAN_MESSAGE_LIMITS["free"]
    )
    return WhatsAppUsageOut(used_this_month=int(used), monthly_limit=monthly_limit, plan=plan)


@router.post("/whatsapp/session")
async def whatsapp_session(
    body: MetaWhatsAppSession,
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Complete WhatsApp Embedded Signup: session payload from FB.login."""
    txn = await _oauth.consume_transaction(db, body.state, "whatsapp")
    if txn is None:
        raise HTTPException(status_code=400, detail="Invalid or expired state")
    # The authenticated tenant MUST own the session row. State entropy alone
    # is strong, but this guarantees a cross-tenant state can never be used
    # (defense-in-depth for the tenant-owned connection model).
    if tenant_id_of(user) != txn.tenant_id:
        logger.warning(
            "Meta WhatsApp session rejected: authenticated tenant %s != txn tenant %s",
            user.id, txn.tenant_id,
        )
        raise HTTPException(
            status_code=403, detail="Session belongs to another tenant"
        )
    tenant_id = txn.tenant_id
    from ...billing.entitlements import entitlement_403, get_entitlements

    ent = await get_entitlements(tenant_id, db)
    if not ent.has_feature("social_inbox"):
        raise entitlement_403(
            "WhatsApp and social inbox are not included in your plan.",
            "social_inbox",
        )

    adapter = _service.get_adapter("whatsapp")
    credentials: dict = {
        "business_id": body.business_id,
        "waba_id": body.waba_id,
        "phone_number_id": body.phone_number_id,
    }
    is_coexistence = body.mode == "coexistence"
    if is_coexistence:
        credentials["connection_type"] = "coexistence"
    try:
        if body.code:
            exchanged = await adapter.exchange_code(body.code)
            # Keep the complete provider payload through classification. The
            # token itself is encrypted by store_connection and never persisted
            # in connection_metadata.
            credentials.update(exchanged)
            credentials["business_id"] = body.business_id or exchanged.get("business_id")
            credentials["waba_id"] = body.waba_id or exchanged.get("waba_id")
            credentials["phone_number_id"] = (
                body.phone_number_id or exchanged.get("phone_number_id")
            )
            from .token_rotation import prepare_whatsapp_credentials

            credentials = await prepare_whatsapp_credentials(adapter, credentials)
        conn = await _service.store_connection(db, tenant_id, "whatsapp", credentials)
        discovered = await adapter.discover_assets(credentials)
        assets = await _service.save_discovered_assets(
            db, tenant_id, "whatsapp", conn, discovered
        )
        # Webhook subscription + number registration. These are best-effort —
        # a failure must not lose the connection the tenant just completed — but
        # the outcome is REPORTED, not swallowed: an unregistered number cannot
        # send, and Meta only allows registration for 14 days after signup.
        token = credentials.get("access_token", "")
        registered: list[str] = []
        failed: list[dict] = []
        if token:
            for asset in assets:
                try:
                    if asset.asset_type == "waba":
                        await adapter.subscribe_app(asset.external_asset_id, token)
                    elif asset.asset_type == "phone_number":
                        if not is_coexistence:
                            await adapter.register_number(
                                asset.external_asset_id, token, pin=body.pin
                            )
                            _remember_pin(asset, body.pin)
                        # In coexistence, the number is already registered
                        asset.status = "registered"
                        registered.append(asset.external_asset_id)
                except MetaAPIError as e:
                    logger.warning(
                        "WhatsApp post-connect step failed asset=%s: %s",
                        asset.external_asset_id, e.status_code,
                    )
                    failed.append({
                        "asset_id": asset.external_asset_id,
                        "asset_type": asset.asset_type,
                        "status": e.status_code,
                    })
            # In coexistence mode, trigger SMB App Data sync after webhook subscription
            if is_coexistence and token:
                from datetime import datetime, timedelta, timezone
                for asset in assets:
                    if asset.asset_type == "phone_number":
                        try:
                            await adapter.sync_smb_app_data(
                                asset.external_asset_id, token, "smb_app_state_sync"
                            )
                            await adapter.sync_smb_app_data(
                                asset.external_asset_id, token, "history"
                            )
                        except MetaAPIError as e:
                            logger.warning(
                                "WhatsApp SMB sync trigger failed phone=%s: %s",
                                asset.external_asset_id, e.status_code,
                            )
                        break  # first phone number only
                # Record the 24h deadline in connection_metadata
                conn.connection_metadata = {
                    **(conn.connection_metadata or {}),
                    "smb_sync_status": "triggered",
                    "smb_sync_deadline": (
                        datetime.now(timezone.utc) + timedelta(hours=24)
                    ).isoformat(),
                }
                db.add(conn)
            # Commit unconditionally: this persists the encrypted PIN and the
            # registered status set above. Skipping it on the happy path would
            # silently discard the PIN the tenant just supplied.
            await db.commit()
    except MetaAPIError as e:
        await _oauth.fail_transaction(db, txn.id)
        raise HTTPException(status_code=e.status_code, detail=e.public)

    needs_pin = (not is_coexistence) and (
        any(
            a["asset_type"] == "phone_number" and a["asset_id"] in
            {r["asset_id"] for r in failed}
            for a in failed
        ) or (
            bool(body.phone_number_id or discovered_has_number(discovered))
            and not body.pin
        )
    )
    return {
        "connected": True,
        "provider": "whatsapp",
        "assets_found": len(assets),
        "registered": registered,
        "registration_failed": failed,
        # The single most important signal for the frontend: the number is live
        # but cannot send until a PIN is supplied.
        "needs_pin": needs_pin,
    }


async def _whatsapp_asset_and_token(db, user, phone_number_id: str):
    """Resolve one tenant phone number and its decrypted access token."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .models import MetaAsset

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "whatsapp",
                MetaAsset.asset_type == "phone_number",
                MetaAsset.external_asset_id == phone_number_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=404, detail="Number not found for this account")
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        raise HTTPException(
            status_code=409, detail="Reconnect WhatsApp — the access token is missing"
        )
    return asset, token


@router.get("/whatsapp/{phone_number_id}/analytics")
async def whatsapp_conversation_analytics(
    phone_number_id: str,
    days: int = Query(30, ge=1, le=90),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Meta-side conversation analytics for a connected WhatsApp number.

    Best-effort: a number with no Meta analytics data returns an empty list,
    and a provider failure is logged and surfaced as 502 through the shared
    upstream error helper — never as raw provider text.
    """
    from datetime import datetime, timedelta, timezone

    from ....core.upstream_errors import upstream_http_error

    _asset, token = await _whatsapp_asset_and_token(db, user, phone_number_id)
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days - 1)
    try:
        adapter = _service.get_adapter("whatsapp")
        return await adapter.get_conversation_analytics(
            phone_number_id, token,
            start=start.isoformat(), end=end.isoformat(),
        )
    except Exception as e:  # noqa: BLE001 - provider error belongs in logs
        raise upstream_http_error(
            e, context=f"whatsapp analytics {phone_number_id[:8]}", status_code=502
        ) from None


@router.post("/whatsapp/{phone_number_id}/register")
async def register_whatsapp_number(
    phone_number_id: str,
    body: MetaRegisterNumberRequest,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Register (or re-register) a number with the tenant's 2-step PIN.

    Meta only accepts registration for 14 days after Embedded Signup, and a
    wrong PIN must be recoverable — so this exists as a first-class retry
    instead of forcing a full reconnect."""
    # The PIN is the only secret protecting registration — throttle guesses
    # at entry (even malformed bodies burn an attempt). Fail-closed default:
    # a Redis outage must not disable brute-force protection.
    if not settings.TESTING and not await rate_limit(
        f"wa:register:{user.id}:{phone_number_id}", 5, 600
    ):
        raise HTTPException(
            status_code=429, detail="Too many attempts — try again in a few minutes"
    )
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .models import MetaAsset
    from .providers.base import MetaAPIError as _MetaAPIError

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "whatsapp",
                MetaAsset.asset_type == "phone_number",
                MetaAsset.external_asset_id == phone_number_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=404, detail="Number not found for this account")

    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        raise HTTPException(
            status_code=409, detail="Reconnect WhatsApp — the access token is missing"
        )

    adapter = _service.get_adapter("whatsapp")
    try:
        await adapter.register_number(phone_number_id, token, pin=body.pin)
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)

    _remember_pin(asset, body.pin)
    asset.status = "registered"
    # A registered number is usable again; the selection flag follows.
    asset.active = True
    await db.commit()
    return {"registered": True, "phone_number_id": phone_number_id}


@router.post("/whatsapp/{phone_number_id}/request-code")
async def request_whatsapp_verification_code(
    phone_number_id: str,
    body: MetaRequestCodeRequest,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Ask Meta to send the number-verification code (SMS or voice)."""
    if not settings.TESTING and not await rate_limit(
        f"wa:request-code:{user.id}:{phone_number_id}", 3, 600
    ):
        raise HTTPException(
            status_code=429, detail="Too many code requests — try again later"
        )
    _asset, token = await _whatsapp_asset_and_token(db, user, phone_number_id)
    adapter = _service.get_adapter("whatsapp")
    try:
        sent = await adapter.request_verification_code(
            phone_number_id, token,
            code_method=body.code_method, language=body.language,
        )
    except MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public) from e
    return {
        "sent": bool(sent),
        "code_method": body.code_method,
        "language": body.language,
    }


@router.post("/whatsapp/{phone_number_id}/verify-code")
async def verify_whatsapp_number_code(
    phone_number_id: str,
    body: MetaVerifyCodeRequest,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Verify the code Meta sent before registering the number."""
    if not settings.TESTING and not await rate_limit(
        f"wa:verify-code:{user.id}:{phone_number_id}", 5, 600
    ):
        raise HTTPException(
            status_code=429, detail="Too many verification attempts — try again later"
        )
    asset, token = await _whatsapp_asset_and_token(db, user, phone_number_id)
    adapter = _service.get_adapter("whatsapp")
    try:
        verified = await adapter.verify_number_code(
            phone_number_id, token, body.code
        )
    except MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public) from e
    if verified:
        asset.status = "verified"
        await db.commit()
    return {"verified": bool(verified), "phone_number_id": phone_number_id}


@router.post("/whatsapp/{phone_number_id}/deregister")
async def deregister_whatsapp_number(
    phone_number_id: str,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove the number from the Cloud API; sending stops immediately."""
    if not settings.TESTING and not await rate_limit(
        f"wa:deregister:{user.id}:{phone_number_id}", 2, 600
    ):
        raise HTTPException(
            status_code=429, detail="Too many attempts — try again later"
        )
    asset, token = await _whatsapp_asset_and_token(db, user, phone_number_id)
    adapter = _service.get_adapter("whatsapp")
    try:
        deregistered = await adapter.deregister_number(phone_number_id, token)
    except MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public) from e
    if deregistered:
        asset.status = "deregistered"
        # A deregistered number cannot send or receive; stop routing to it
        # until it is registered again.
        asset.active = False
        await db.commit()
    return {
        "deregistered": bool(deregistered),
        "phone_number_id": phone_number_id,
    }


@router.post("/whatsapp/{phone_number_id}/two-step")
async def set_whatsapp_two_step_pin(
    phone_number_id: str,
    body: MetaTwoStepPinRequest,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Set or change the number's two-step-verification PIN."""
    if not settings.TESTING and not await rate_limit(
        f"wa:two-step:{user.id}:{phone_number_id}", 5, 600
    ):
        raise HTTPException(
            status_code=429, detail="Too many attempts — try again later"
        )
    asset, token = await _whatsapp_asset_and_token(db, user, phone_number_id)
    adapter = _service.get_adapter("whatsapp")
    try:
        updated = await adapter.set_two_step_pin(
            phone_number_id, token, body.pin
        )
    except MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public) from e
    if updated:
        _remember_pin(asset, body.pin)
        await db.commit()
    return {"updated": bool(updated), "phone_number_id": phone_number_id}


@router.get("/whatsapp/{phone_number_id}/profile", response_model=WhatsAppProfileOut)
async def get_whatsapp_profile(
    phone_number_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch the live WhatsApp business profile from Meta (not cached)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .models import MetaAsset
    from .providers.base import MetaAPIError as _MetaAPIError

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "whatsapp",
                MetaAsset.asset_type == "phone_number",
                MetaAsset.external_asset_id == phone_number_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=404, detail="Number not found for this account")
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        raise HTTPException(status_code=409, detail="Reconnect WhatsApp — the access token is missing")
    adapter = _service.get_adapter("whatsapp")
    stored_profile = (asset.asset_metadata or {}).get("business_profile") or {}
    try:
        data = await adapter.get_business_profile(phone_number_id, token)
    except _MetaAPIError as e:
        # Graph being unreachable is not a reason to blank the editor: fall
        # back to the persisted copy so the tenant still sees their profile
        # (flagged stale). 404/5xx only when there is nothing stored.
        if stored_profile:
            return _profile_out(
                stored_profile,
                (asset.asset_metadata or {}).get("business_profile_synced_at"),
                stale=True,
            )
        raise HTTPException(status_code=e.status_code, detail=e.public)
    # An empty live read must never blank the editor (or wipe storage):
    # fall back to the last persisted copy.
    if not data and stored_profile:
        return _profile_out(
            stored_profile,
            (asset.asset_metadata or {}).get("business_profile_synced_at"),
        )
    synced_at = _persist_profile(asset, data)
    db.add(asset)
    await db.commit()
    return _profile_out(data, synced_at)


@router.patch("/whatsapp/{phone_number_id}/profile", response_model=WhatsAppProfileOut)
async def update_whatsapp_profile(
    phone_number_id: str,
    body: WhatsAppProfileUpdate,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update allowlisted business profile fields on Meta."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .models import MetaAsset
    from .providers.base import MetaAPIError as _MetaAPIError

    # Convenience surface, not a brute-force target: fail-open on a Redis
    # blip so an outage never blocks profile editing.
    if not settings.TESTING and not await rate_limit(
        f"wa:profile:{user.id}:{phone_number_id}", 10, 60, fail_closed=False
    ):
        raise HTTPException(status_code=429, detail="Too many updates — slow down for a moment")

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "whatsapp",
                MetaAsset.asset_type == "phone_number",
                MetaAsset.external_asset_id == phone_number_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=404, detail="Number not found for this account")
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        raise HTTPException(status_code=409, detail="Reconnect WhatsApp — the access token is missing")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    stored_profile = (asset.asset_metadata or {}).get("business_profile") or {}
    if "vertical" in fields and fields["vertical"]:
        fields["vertical"] = _normalize_vertical(fields["vertical"])
    if "websites" in fields:
        fields["websites"] = [w if w.startswith("http") else f"https://{w}" for w in fields["websites"]][:2]
    adapter = _service.get_adapter("whatsapp")
    try:
        data = await adapter.set_business_profile(phone_number_id, token, fields)
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)
    # Graph acknowledged the write but the re-read came back empty — keep the
    # stored copy and overlay what we just saved instead of blanking it.
    if not data:
        data = {**stored_profile, **fields}
    synced_at = _persist_profile(asset, data)
    db.add(asset)
    await db.commit()

    # Keep the AI facts row in step (address/website/email feed answers).
    from ...profile.facts_store import rebuild_facts_safe

    await rebuild_facts_safe(db, tenant_id_of(user))
    return _profile_out(data, synced_at)


@router.get("/instagram/{ig_id}/profile", response_model=InstagramProfileOut)
async def get_instagram_profile(
    ig_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch the live Instagram business profile from Meta.

    Read-only by Meta's design: the IG User reference states updating is not
    supported, so there is no sibling PATCH. A short redis cache absorbs tab
    clicks between live reads (`refresh=1` bypasses it); a failed Graph read
    falls back to the persisted snapshot (flagged stale) rather than blanking
    the page.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .igcache import PROFILE_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .models import MetaAsset
    from .providers.base import MetaAPIError as _MetaAPIError

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "instagram",
                MetaAsset.asset_type == "ig_account",
                MetaAsset.external_asset_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=404, detail="Instagram account not found for this workspace")

    meta = asset.asset_metadata or {}
    stored = meta.get("business_profile") or {}
    page_name = meta.get("parent_page_name")

    def _out(data: dict, synced_at: str | None, stale: bool) -> InstagramProfileOut:
        return InstagramProfileOut(
            username=data.get("username"),
            name=data.get("name"),
            biography=data.get("biography"),
            website=data.get("website"),
            profile_picture_url=data.get("profile_picture_url"),
            followers_count=int(data.get("followers_count") or 0),
            follows_count=int(data.get("follows_count") or 0),
            media_count=int(data.get("media_count") or 0),
            status=asset.status,
            eligibility=meta.get("eligibility"),
            parent_page_id=asset.parent_asset_id,
            parent_page_name=page_name,
            synced_at=synced_at,
            stale=stale,
        )

    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        if stored:
            return _out(stored, meta.get("business_profile_synced_at"), stale=True)
        raise HTTPException(
            status_code=409, detail="Reconnect Instagram — the access token is missing"
        )

    if not refresh:
        cached = await _cache_get("profile", ig_id)
        if cached:
            return _out(cached, cached.get("_synced_at"), stale=False)

    adapter = _service.get_adapter("instagram")
    try:
        data = await adapter.get_business_profile(ig_id, token)
    except _MetaAPIError as e:
        if stored:
            return _out(stored, meta.get("business_profile_synced_at"), stale=True)
        raise HTTPException(status_code=e.status_code, detail=e.public)

    # An empty live read must never blank the page or wipe the snapshot.
    if not data or not data.get("username"):
        return _out(stored or data, meta.get("business_profile_synced_at"), stale=True)

    synced_at = _persist_profile(asset, data)
    db.add(asset)
    await db.commit()
    await _cache_set(
        "profile", ig_id, {**data, "_synced_at": synced_at}, PROFILE_TTL_SECONDS
    )
    return _out(data, synced_at, stale=False)


@router.get("/instagram/{ig_id}/audience", response_model=InstagramAudienceOut)
async def get_instagram_audience(
    ig_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """People who engaged with the account, plus aggregate follower demographics.

    There is no follower roster anywhere in this response on purpose: Meta does
    not expose follower/following lists. Commenters are read live from Graph
    (our webhooks parse comment events but the consumer drops them), and DM
    contacts come from our own inbox, so both sides hold real usernames and
    therefore real profile links. A short redis cache absorbs tab clicks;
    `refresh=1` bypasses it.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from ..models import ContactProfile
    from .credentials import decrypt_connection_token
    from .igcache import LIST_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .models import MetaAsset
    from .providers.base import MetaAPIError as _MetaAPIError

    tenant = tenant_id_of(user)
    asset = (
        await db.execute(
            select(MetaAsset)
            # The token lives on the connection; lazy-loading it here would
            # touch the DB outside the async context.
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant,
                MetaAsset.provider == "instagram",
                MetaAsset.asset_type == "ig_account",
                MetaAsset.external_asset_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(
            status_code=404, detail="Instagram account not found for this workspace"
        )

    people: list[InstagramPerson] = []

    if not refresh:
        cached = await _cache_get("audience", ig_id)
        if cached is not None:
            return InstagramAudienceOut(**cached)

    # 1. DM contacts — people who actually wrote to us.
    contacts = (
        await db.execute(
            select(ContactProfile)
            .where(
                ContactProfile.tenant_id == tenant,
                ContactProfile.platform == "instagram",
            )
            .order_by(ContactProfile.profile_fetched_at.desc().nullslast())
        )
    ).scalars().all()
    for c in contacts:
        people.append(
            InstagramPerson(
                source="dm",
                ig_id=c.contact_id,
                username=c.username,
                name=c.name or c.username,
                occurred_at=c.profile_fetched_at.isoformat() if c.profile_fetched_at else None,
                profile_url=f"https://instagram.com/{c.username}" if c.username else None,
            )
        )

    token = decrypt_connection_token(asset.connection) if asset.connection else None
    comments_unavailable = None
    demographics = InstagramDemographics()

    if not token:
        comments_unavailable = "Reconnect Instagram to read comments and insights."
    else:
        adapter = _service.get_adapter("instagram")
        try:
            people.extend(
                InstagramPerson(**c)
                for c in await adapter.get_recent_commenters(ig_id, token)
            )
        except _MetaAPIError as e:
            comments_unavailable = str(e)

        try:
            demographics = InstagramDemographics(
                available=True, **await adapter.get_follower_demographics(ig_id, token)
            )
        except _MetaAPIError as e:
            # Common and expected: missing insights scope, or under 100
            # followers. Say so instead of rendering an empty panel.
            demographics = InstagramDemographics(
                available=False, reason=_demographics_reason(e)
            )

    people.sort(key=lambda p: p.occurred_at or "", reverse=True)
    out = InstagramAudienceOut(
        people=people, demographics=demographics, comments_unavailable=comments_unavailable
    )
    # Only the token-present path is cached — a "Reconnect" banner must not
    # outlive the reconnect itself.
    if token:
        await _cache_set("audience", ig_id, out.model_dump(), LIST_TTL_SECONDS)
    return out


def _demographics_reason(exc: MetaAPIError) -> str:
    detail = str(exc).lower()
    if "metric" in detail or "permission" in detail or "(#10" in detail:
        return (
            "Instagram does not share follower demographics for this account "
            "yet — it needs the insights permission and at least 100 followers."
        )
    return f"Could not read follower demographics: {exc}"


@router.get("/instagram/{ig_id}/posts", response_model=InstagramPostsOut)
async def get_instagram_posts(
    ig_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Your own recent Instagram posts with their recent comments.

    An account with no posts returns an empty list - that is the truthful
    answer, not an error. `unavailable` is only set when the read itself could
    not be made (missing token, revoked scope). The Posts and Comments tabs
    both read this endpoint, so a short redis cache halves the Graph traffic;
    `refresh=1` bypasses it.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .igcache import LIST_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .models import MetaAsset

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "instagram",
                MetaAsset.asset_type == "ig_account",
                MetaAsset.external_asset_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(
            status_code=404, detail="Instagram account not found for this workspace"
        )
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        return InstagramPostsOut(
            unavailable="Reconnect Instagram to see your posts."
        )

    if not refresh:
        cached = await _cache_get("posts", ig_id)
        if cached is not None:
            return InstagramPostsOut(**cached)

    adapter = _service.get_adapter("instagram")
    out = InstagramPostsOut(
        posts=[InstagramPostOut(**p) for p in await adapter.get_recent_posts(ig_id, token)]
    )
    await _cache_set("posts", ig_id, out.model_dump(), LIST_TTL_SECONDS)
    return out


@router.get("/instagram/{ig_id}/stories", response_model=InstagramStoriesOut)
async def get_instagram_stories(
    ig_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The account's own live stories — the only stories edge the API offers.

    Stories expire after 24h, so this is a "what is up right now" read: an
    empty list means nothing is live, not that something failed. Other
    accounts' stories are private, and the viewer list is exposed to no one.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .igcache import LIST_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .models import MetaAsset

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "instagram",
                MetaAsset.asset_type == "ig_account",
                MetaAsset.external_asset_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(
            status_code=404, detail="Instagram account not found for this workspace"
        )
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        return InstagramStoriesOut()

    if not refresh:
        cached = await _cache_get("stories", ig_id)
        if cached is not None:
            return InstagramStoriesOut(**cached)

    adapter = _service.get_adapter("instagram")
    out = InstagramStoriesOut(
        stories=[{"id": s.get("id"), "media_type": s.get("media_type"),
                  "media_url": s.get("media_url"), "timestamp": s.get("timestamp")}
                 for s in await adapter.get_stories(ig_id, token)]
    )
    await _cache_set("stories", ig_id, out.model_dump(), LIST_TTL_SECONDS)
    return out


async def _instagram_asset_or_404(db: AsyncSession, user: User, ig_id: str):
    """Tenant-scoped IG asset for the comment endpoints, with its token.

    Comment writes act on the tenant's own media only — the 404 here is the
    tenant boundary, and the token rides the same encrypted connection as
    every other IG read."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .models import MetaAsset

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "instagram",
                MetaAsset.asset_type == "ig_account",
                MetaAsset.external_asset_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(
            status_code=404, detail="Instagram account not found for this workspace"
        )
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    return asset, token


async def _stored_comment_out(row) -> InstagramStoredCommentOut:
    from ..service import decrypt_message_content

    return InstagramStoredCommentOut(
        id=row.id,
        comment_id=row.platform_comment_id,
        parent_comment_id=row.parent_platform_comment_id,
        media_id=row.media_id,
        direction=row.direction,
        # Stored encrypted at rest; the UI must never show ciphertext.
        content=decrypt_message_content(row.content),
        author_id=row.author_id,
        author_name=row.author_name,
        like_count=row.like_count,
        hidden=row.hidden,
        status=row.status,
        error=row.error,
        sentiment=row.sentiment,
        platform_timestamp=row.platform_timestamp,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
    )


async def _mark_comment_deleted(db: AsyncSession, row, tenant_id: str, platform: str) -> None:
    """Record that a comment is gone and notify open inbox tabs."""
    from datetime import datetime, timezone

    from ...channels.realtime import publish_inbox_event

    row.deleted_at = row.deleted_at or datetime.now(timezone.utc)
    db.add(row)
    await db.commit()
    await publish_inbox_event(tenant_id, {
        "type": "comment_deleted",
        "id": row.id,
        "channel_id": row.channel_id,
        "platform": platform,
    })


@router.get("/instagram/{ig_id}/automation")
async def get_instagram_automation(
    ig_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """This Instagram channel's comment Autopilot switches."""
    from sqlalchemy import select

    from ...channels.models import Channel
    from .ig_automation import get_settings, settings_out

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "instagram",
                Channel.platform_user_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=404, detail="Instagram channel not found")
    return settings_out(await get_settings(db, channel.id), channel.id)


@router.put("/instagram/{ig_id}/automation")
async def set_instagram_automation(
    ig_id: str,
    body: InstagramAutomationIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update comment Autopilot for one Instagram channel (named fields only)."""
    from sqlalchemy import select

    from ...channels.models import Channel
    from .ig_automation import get_or_create_settings, settings_out

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "instagram",
                Channel.platform_user_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=404, detail="Instagram channel not found")
    row = await get_or_create_settings(db, channel.id)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    return settings_out(row, channel.id)


@router.get("/instagram/{ig_id}/comments", response_model=InstagramCommentsOut)
async def list_instagram_comments(
    ig_id: str,
    media_id: str | None = Query(None),
    limit: int = Query(100, le=200),
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The comment inbox: stored comments on this account's own media.

    Webhooks write rows as they arrive; ``refresh=1`` reconciles recent media
    comments from Graph so a dropped delivery is recovered without waiting for
    a redelivery. The read is idempotent by platform comment id."""
    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment, ContactProfile
    from .comment_sync import sync_instagram_comments

    asset, token = await _instagram_asset_or_404(db, user, ig_id)
    tenant_id = tenant_id_of(user)

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "instagram",
                Channel.platform_user_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        return InstagramCommentsOut()
    if refresh:
        try:
            await sync_instagram_comments(
                db, channel=channel, asset=asset, token=token
            )
        except Exception as e:  # noqa: BLE001 - webhook rows remain readable
            logger.warning(
                "Instagram comment sync failed channel=%s: %s", channel.id, e
            )

    query = (
        select(ChannelComment)
        .where(ChannelComment.channel_id == channel.id)
        .order_by(ChannelComment.created_at.desc())
        .limit(limit)
    )
    if media_id:
        query = query.where(ChannelComment.media_id == media_id)
    rows = (await db.execute(query)).scalars().all()

    # The webhook usually carries the commenter's username, but when it
    # doesn't, fall back to the contact cache the DM pipeline maintains.
    missing = [
        r.author_id
        for r in rows
        if r.direction == "inbound" and r.author_id and not r.author_name
    ]
    names: dict[str, str] = {}
    if missing:
        profiles = (
            await db.execute(
                select(ContactProfile).where(
                    ContactProfile.tenant_id == tenant_id,
                    ContactProfile.platform == "instagram",
                    ContactProfile.contact_id.in_(missing),
                )
            )
        ).scalars().all()
        names = {p.contact_id: (p.name or p.username or "") for p in profiles}

    out = []
    for r in rows:
        item = await _stored_comment_out(r)
        if not item.author_name and r.author_id:
            item.author_name = names.get(r.author_id) or None
        out.append(item)
    return InstagramCommentsOut(comments=out)


@router.get("/instagram/{ig_id}/comments/summary")
async def instagram_comments_summary(
    ig_id: str,
    days: int = Query(30, ge=1, le=365),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The comment dashboard: sentiment split, top words and top questions.

    Computed on read from this channel's stored comments (bounded window) -
    no model call, no extra table. A channel with no stored comments simply
    returns zeros.
    """
    from .comment_insights import summarize_channel
    from ...channels.models import Channel
    from sqlalchemy import select

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "instagram",
                Channel.platform_user_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=404, detail="Instagram account not found")
    return await summarize_channel(db, channel.id, days=days)


@router.post(
    "/instagram/{ig_id}/comments/{comment_id}/replies",
    response_model=InstagramStoredCommentOut,
)
async def reply_to_instagram_comment(
    ig_id: str,
    comment_id: str,
    body: InstagramCommentReplyIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reply to a comment on the tenant's own media, from Sayvors.

    Send → store → realtime, in that order: the reply is public speech for
    the tenant's brand, so a Meta failure surfaces BOTH as a 502 and as a
    failed row in the thread (visible, retryable — never silently lost)."""
    from datetime import datetime, timezone
    import uuid

    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment
    from ...channels.realtime import publish_inbox_event
    from ..service import encrypt_message_content

    asset, token = await _instagram_asset_or_404(db, user, ig_id)
    tenant_id = tenant_id_of(user)
    if not token:
        raise HTTPException(
            status_code=403, detail="Instagram account has no access token stored"
        )

    parent = (
        await db.execute(
            select(ChannelComment).where(
                ChannelComment.platform_comment_id == comment_id,
            )
        )
    ).scalar_one_or_none()

    adapter = _service.get_adapter("instagram")
    try:
        provider_id = await adapter.reply_to_comment(comment_id, token, body.message)
    except MetaAPIError as e:
        if parent is not None:
            db.add(ChannelComment(
                id=str(uuid.uuid4()),
                channel_id=parent.channel_id,
                parent_platform_comment_id=comment_id,
                media_id=parent.media_id,
                direction="outbound",
                content=encrypt_message_content(body.message),
                status="failed",
                error=str(e)[:500],
            ))
            await db.commit()
        raise upstream_http_error(e, context="Meta comment action failed") from None

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "instagram",
                Channel.platform_user_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        # Replying to a comment whose thread we never stored (webhook gap):
        # the channel row is what future comments of this account hang off.
        channel = Channel(
            id=str(uuid.uuid4()),
            user_id=tenant_id,
            platform="instagram",
            platform_user_id=ig_id,
            display_name=asset.username,
            status="active",
        )
        db.add(channel)
        await db.flush()

    row = ChannelComment(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        platform_comment_id=provider_id[:200] or None,
        parent_platform_comment_id=comment_id,
        media_id=parent.media_id if parent else None,
        direction="outbound",
        content=encrypt_message_content(body.message),
        status="sent",
    )
    db.add(row)
    await db.commit()
    await publish_inbox_event(tenant_id, {
        "type": "comment",
        "id": row.id,
        "channel_id": channel.id,
        "platform": "instagram",
        "comment_id": row.platform_comment_id,
        "parent_comment_id": comment_id,
        "media_id": row.media_id,
        "direction": "outbound",
        # Stored encrypted like every comment row; the frame carries the
        # plaintext the operator just typed.
        "content": body.message,
        "status": "sent",
        "created_at": row.created_at,
    })
    return await _stored_comment_out(row)


@router.post(
    "/instagram/{ig_id}/comments/{comment_id}/hide",
    response_model=InstagramCommentActionOut,
)
async def hide_instagram_comment(
    ig_id: str,
    comment_id: str,
    body: InstagramCommentHideIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Hide or unhide a comment on the tenant's own media.

    Meta's rule, not ours: a hidden comment stays visible to its author and
    their followers — it just leaves the public feed."""
    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment
    from ...channels.realtime import publish_inbox_event

    _asset, token = await _instagram_asset_or_404(db, user, ig_id)
    if not token:
        raise HTTPException(
            status_code=403, detail="Instagram account has no access token stored"
        )
    adapter = _service.get_adapter("instagram")
    missing = False
    try:
        await adapter.set_comment_hidden(comment_id, token, body.hidden)
    except MetaAPIError as e:
        if not meta_object_missing(e):
            raise upstream_http_error(e, context="Meta comment action failed") from None
        missing = True
        logger.info("Instagram comment %s no longer exists on Meta", comment_id[:32])

    row = (
        await db.execute(
            select(ChannelComment)
            .join(Channel, ChannelComment.channel_id == Channel.id)
            .where(
                ChannelComment.platform_comment_id == comment_id,
                Channel.user_id == tenant_id_of(user),
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        if missing:
            await _mark_comment_deleted(db, row, tenant_id_of(user), "instagram")
            return InstagramCommentActionOut(ok=True, hidden=body.hidden)
        row.hidden = body.hidden
        db.add(row)
        await db.commit()
        await publish_inbox_event(tenant_id_of(user), {
            "type": "comment_updated",
            "id": row.id,
            "channel_id": row.channel_id,
            "platform": "instagram",
            "hidden": row.hidden,
        })
    return InstagramCommentActionOut(ok=True, hidden=body.hidden)


@router.delete(
    "/instagram/{ig_id}/comments/{comment_id}",
    response_model=InstagramCommentActionOut,
)
async def delete_instagram_comment(
    ig_id: str,
    comment_id: str,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a comment on the tenant's own media, permanently.

    The row keeps its place in the inbox history with deleted_at set —
    the tenant sees what was removed and when, not a hole in the thread."""
    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment

    _asset, token = await _instagram_asset_or_404(db, user, ig_id)
    if not token:
        raise HTTPException(
            status_code=403, detail="Instagram account has no access token stored"
        )
    adapter = _service.get_adapter("instagram")
    try:
        await adapter.delete_comment(comment_id, token)
    except MetaAPIError as e:
        if not meta_object_missing(e):
            raise upstream_http_error(e, context="Meta comment action failed") from None
        logger.info("Instagram comment %s already gone on Meta; marking deleted locally", comment_id[:32])

    row = (
        await db.execute(
            select(ChannelComment)
            .join(Channel, ChannelComment.channel_id == Channel.id)
            .where(
                ChannelComment.platform_comment_id == comment_id,
                Channel.user_id == tenant_id_of(user),
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        await _mark_comment_deleted(db, row, tenant_id_of(user), "instagram")
    return InstagramCommentActionOut(ok=True)


async def _assert_media_fetchable(url: str, *, what: str = "Instagram") -> None:
    """Preflight-check that a tenant-supplied image URL is publicly reachable
    and safe to fetch server-side.

    Meta's servers download the image themselves, so the URL must answer
    publicly right now. We validate the URL (SSRF guard + DNS pinning via
    fetch_pinned_status) before Meta ever sees it — a dead tunnel or wrong
    host becomes an actionable error instead of Meta's cryptic 9004.

    Only reachability is confirmed: HEAD is used, no body is read, and no
    content-type restriction is applied (images are not crawlable text).
    Every redirect hop is re-validated and re-pinned.

    Upstream status codes and URLs are NEVER echoed in responses — generic
    messages only, to avoid leaking internal network topology.
    """
    last_error = ""
    for attempt in range(2):
        try:
            # SSRF guard: scheme must be http(s), no embedded credentials,
            # host must resolve to a globally routable IP.
            assert_public_http_url(url)
            # DNS-pinned reachability check (sync httpcore, off event loop).
            status = await asyncio.to_thread(fetch_pinned_status, url, timeout=10.0)
            if 200 <= status < 400:
                return
            last_error = f"HTTP {status}"
        except UnsafeUrlError:
            # SSRF or malformed URL: never retry, never leak details.
            raise HTTPException(
                status_code=400,
                detail=f"{what} media URL is not publicly reachable or unsafe.",
            ) from None
        except Exception as e:
            last_error = type(e).__name__
        if attempt == 0:
            await asyncio.sleep(2)
    raise HTTPException(
        status_code=502,
        detail=(
            f"{what} could not reach the media URL — the public connection "
            "failed. Publish again in a moment."
        ),
    )


def _publish_error_detail(e: MetaAPIError) -> str:
    """Safe client text for a failed Instagram publish.

    The raw Meta error is already logged by the caller. Keep the one hint
    that actually fixes the common failure: scopes are minted at OAuth time,
    so adding instagram_content_publish to the app does nothing until the
    account is reconnected.
    """
    detail = "Meta rejected the post. Try again shortly."
    low = str(e).lower()
    if any(k in low for k in ("permission", "scope", "authorize", "oauth", "capability")):
        detail = (
            "Meta rejected the post: the app needs the "
            "instagram_content_publish permission, and the Instagram account "
            "must be reconnected in Sayvors so the new scope lands in its token."
        )
    return detail


async def _record_hub_publish_jobs(
    db: AsyncSession,
    *,
    tenant_id: str,
    platform: str,
    asset_id: str,
    entries: list[dict],
) -> None:
    """Write a hub's direct publish into the publish job feed.

    Hub composers post straight through Graph (carousels, stories, photos,
    links, scheduled posts) rather than the queued composer; without a job
    row the post is invisible in the published-posts feed and has no removal
    action. Each published object gets a succeeded job so the existing delete
    flow can take it down. The post is already live on the platform: a
    bookkeeping failure is logged, never a 502.
    """
    import uuid
    from datetime import datetime, timezone

    from ...jobs.models import Job, JobStatus
    from ...jobs.types import JobType

    now = datetime.now(timezone.utc)
    try:
        for entry in entries:
            job_id = str(uuid.uuid4())
            method = str(entry["method"])
            db.add(Job(
                id=job_id,
                tenant_id=tenant_id,
                job_type=JobType.post_publish.value,
                lane="publishing",
                status=JobStatus.succeeded.value,
                priority=50,
                payload={
                    "platform": platform,
                    "external_asset_id": asset_id,
                    "method": method,
                    "caption": entry.get("caption") or "",
                    "media_url": entry.get("media_url"),
                    "media_type": entry.get("media_type") or "image",
                    "scheduled_at": entry.get("scheduled_at"),
                    "delete_at": None,
                },
                result=entry["result"],
                subject_type="post",
                subject_id=job_id,
                lane_key=f"{tenant_id}:{platform}:{asset_id}:{method}:{job_id}"[:200],
                attempts=1,
                max_attempts=5,
                next_run_at=now,
            ))
        await db.commit()
    except Exception as e:  # noqa: BLE001 - the post is already live
        logger.exception(
            "Could not record publish job for hub-posted %s media asset=%s: %s",
            platform, asset_id, e,
        )
        try:
            await db.rollback()
        except Exception:
            pass


@router.post("/instagram/{ig_id}/posts/publish", response_model=InstagramPublishOut)
async def publish_instagram_post(
    ig_id: str,
    body: InstagramPublishIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Publish images to the tenant's OWN Instagram feed.

    One url is a single post; several become a carousel (caption lives on
    the carousel container, per Meta's rule, as do location and the
    Facebook cross-post; alt text rides each child). Two Graph calls —
    container, then publish — and a failure at either surfaces as a 502
    with Meta's message; there is no partial post to store. Media must
    sit at public urls: Meta's servers fetch them, so anything behind a
    login 404s. Story images (pre-cropped to 9:16 by the client) are
    published as stories after the feed post succeeds.
    """
    _asset, token = await _instagram_asset_or_404(db, user, ig_id)
    if not token:
        raise HTTPException(
            status_code=403, detail="Instagram account has no access token stored"
        )
    # Preflight only outside tests: the suite's graph captures stub the
    # adapter, and the urls in test bodies are fakes that answer nothing.
    if not settings.TESTING:
        for _url in [*body.image_urls, *(body.story_image_urls or [])]:
            await _assert_media_fetchable(str(_url))

    adapter = _service.get_adapter("instagram")
    location_id = body.location_id or None
    alt_text = (body.alt_text or "").strip() or None
    share = body.share_to_facebook or None
    try:
        if len(body.image_urls) == 1:
            creation_id = await adapter.create_media_container(
                ig_id, token,
                image_url=str(body.image_urls[0]),
                caption=body.caption or None,
                location_id=location_id,
                share_to_facebook=share,
                alt_text=alt_text,
            )
        else:
            children = [
                await adapter.create_media_container(
                    ig_id, token, image_url=str(url), is_carousel_item=True,
                    alt_text=alt_text,
                )
                for url in body.image_urls
            ]
            creation_id = await adapter.create_carousel_container(
                ig_id, token, children=children, caption=body.caption or None,
                location_id=location_id, share_to_facebook=share,
            )
        if not creation_id:
            raise HTTPException(
                status_code=502,
                detail="Instagram accepted the media but returned no container id.",
            )
        media_id = await adapter.publish_media_container(ig_id, token, creation_id)
    except MetaAPIError as e:
        logger.warning("Instagram publish failed for %s: %s", ig_id, e)
        raise HTTPException(
            status_code=502,
            detail=_publish_error_detail(e),
        )

    if not media_id:
        raise HTTPException(
            status_code=502,
            detail="Instagram published the container but returned no media id.",
        )

    story_media_ids: list[str] = []
    story_published: list[tuple[str, str]] = []
    if body.story_image_urls:
        for story_url in body.story_image_urls:
            try:
                story_container = await adapter.create_story_container(
                    ig_id, token, image_url=str(story_url),
                )
                if not story_container:
                    continue
                story_id = await adapter.publish_media_container(
                    ig_id, token, story_container,
                )
            except MetaAPIError as e:
                # The feed post is already live — a refused story must not
                # 502 the whole request, but the tenant must hear about it.
                logger.warning("Instagram story publish failed for %s: %s", ig_id, e)
                story_media_ids.append(f"failed: {str(e)[:150]}")
                continue
            if story_id:
                story_media_ids.append(story_id)
                story_published.append((str(story_url), story_id))

    entries = [{
        "method": "post",
        "caption": body.caption or "",
        "media_url": str(body.image_urls[0]),
        "media_type": "image",
        "result": {
            "provider": "instagram",
            "media_id": media_id,
            "method": "post",
            "asset_id": ig_id,
        },
    }]
    entries += [{
        "method": "story",
        "caption": "",
        "media_url": story_url,
        "media_type": "image",
        "result": {
            "provider": "instagram",
            "media_id": story_id,
            "method": "story",
            "asset_id": ig_id,
        },
    } for story_url, story_id in story_published]
    await _record_hub_publish_jobs(
        db,
        tenant_id=tenant_id_of(user),
        platform="instagram",
        asset_id=ig_id,
        entries=entries,
    )

    return InstagramPublishOut(media_id=media_id, story_media_ids=story_media_ids)


@router.get(
    "/instagram/{ig_id}/publishing-limit",
    response_model=InstagramPublishingLimitOut,
)
async def instagram_publishing_limit(
    ig_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Posts left in Meta's rolling 24h publishing window (50/day cap).

    The adapter degrades a refused read to zeros — the composer hides the
    quota line then, it never blocks composing."""
    _asset, token = await _instagram_asset_or_404(db, user, ig_id)
    if not token:
        raise HTTPException(
            status_code=403, detail="Instagram account has no access token stored"
        )
    data = await _service.get_adapter("instagram").get_publishing_limit(ig_id, token)
    return InstagramPublishingLimitOut(**data)


@router.get(
    "/instagram/{ig_id}/locations",
    response_model=InstagramLocationsOut,
)
async def search_instagram_locations(
    ig_id: str,
    q: str = Query(min_length=2, max_length=120),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Place search for the composer's location picker.

    Meta tags locations by Facebook Page id, and only Facebook-linked
    accounts can search them — the adapter degrades a refused search to
    [], and the composer hides the field when it stays empty."""
    _asset, token = await _instagram_asset_or_404(db, user, ig_id)
    if not token:
        raise HTTPException(
            status_code=403, detail="Instagram account has no access token stored"
        )
    found = await _service.get_adapter("instagram").search_locations(token, q)
    return InstagramLocationsOut(
        locations=[InstagramLocationOut(**p) for p in found]
    )


@router.post(
    "/instagram/{ig_id}/caption/suggest",
    response_model=InstagramCaptionOut,
)
async def suggest_instagram_caption(
    ig_id: str,
    body: InstagramCaptionSuggestIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Draft an Instagram caption with the tenant's own enabled AI model.

    One-shot generation, nothing stored, nothing posted — the caption
    lands in the composer's textarea where the tenant edits and chooses.
    Uses the tenant's Instagram profile name/username for voice when the
    asset carries it."""
    _asset, _token = await _instagram_asset_or_404(db, user, ig_id)
    from ...llm.gateway import LLMMessage, complete, resolve_tenant_model

    try:
        model_id = await resolve_tenant_model(db)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    account = _asset.username or _asset.name or "a business"
    steering = [
        f"The image shows: {body.hint.strip()}" if body.hint.strip() else "",
        (
            "Continue/rewrite this draft in the same voice:\n"
            f"{body.current_caption.strip()}"
        ) if body.current_caption.strip() else "",
    ]
    try:
        resp = await complete(
            model=model_id,
            messages=[
                LLMMessage(role="user", content="\n\n".join(s for s in steering if s).strip() or "Write a caption for the business's next Instagram post."),
            ],
            system_prompt=(
                "You write Instagram captions for businesses. You are writing "
                f"for {account}. Match the business's voice; stay concrete and "
                "human — no corporate filler. Up to 3 short paragraphs, emojis "
                "welcome but sparse, at most 5 hashtags at the very end. "
                "Reply with ONLY the caption text, nothing else. "
                f"Maximum {2200} characters."
            ),
            temperature=0.8,
            max_tokens=400,
            tenant_id=tenant_id_of(user),
            purpose="instagram.caption_suggest",
        )
    except Exception as e:  # ProviderError and transport failures alike
        raise upstream_http_error(
            e,
            context="Instagram caption generation failed",
            detail="Caption generation is temporarily unavailable. Try again shortly.",
        ) from None
    caption = (resp.content or "").strip()
    if not caption:
        raise HTTPException(status_code=502, detail="The model returned an empty caption.")
    return InstagramCaptionOut(caption=caption[:2200])


@router.get(
    "/instagram/{ig_id}/media/{media_id}/insights",
    response_model=InstagramMediaInsightsOut,
)
async def get_instagram_media_insights(
    ig_id: str,
    media_id: str,
    media_type: str | None = Query(None),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reach / saves / shares for one post, fetched lazily on modal open.

    Owner-only insights: the read needs instagram_manage_insights and carousels
    refuse the `saved` metric entirely, so an unavailable answer is a normal
    response (available=false with the reason), never an error.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .igcache import LIST_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .models import MetaAsset

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "instagram",
                MetaAsset.asset_type == "ig_account",
                MetaAsset.external_asset_id == ig_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(
            status_code=404, detail="Instagram account not found for this workspace"
        )
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        return InstagramMediaInsightsOut(
            reason="Reconnect Instagram to see post insights."
        )

    cache_kind = "insights"
    if not (cached := await _cache_get(cache_kind, media_id)):
        from .providers.base import MetaAPIError as _MetaAPIError

        adapter = _service.get_adapter("instagram")
        try:
            raw = await adapter.get_media_insights(media_id, token, media_type)
        except _MetaAPIError as e:
            raw = {}
            reason = str(e)
        else:
            reason = None
        if not raw:
            out = InstagramMediaInsightsOut(
                available=False,
                reason=reason
                or "Instagram did not return insights for this post (it needs the insights permission).",
            )
        else:
            out = InstagramMediaInsightsOut(
                available=True,
                impressions=raw.get("impressions"),
                reach=raw.get("reach"),
                saves=raw.get("saved"),
                shares=raw.get("shares"),
                views=raw.get("video_views") or raw.get("plays"),
            )
        await _cache_set(cache_kind, media_id, out.model_dump(), LIST_TTL_SECONDS)
        return out
    return InstagramMediaInsightsOut(**cached)


# ---------------------------------------------------------------------------
# Facebook Page hub. Same shape as the Instagram block above, with one big
# difference: the PAGE token lives on the asset row
# (asset_metadata["page_access_token"]) — never the connection, which holds
# the user/business token from OAuth.


async def _facebook_asset_or_404(db: AsyncSession, user: User, page_id: str):
    """Tenant-scoped Page asset for the FB endpoints, with its page token.

    The 404 is the tenant boundary. The token comes from the asset's
    metadata, where /me/accounts discovery stored it at connect time —
    an asset without one needs a reconnect (scopes mint at OAuth time)."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .models import MetaAsset

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "facebook",
                MetaAsset.asset_type == "page",
                MetaAsset.external_asset_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(
            status_code=404, detail="Facebook Page not found for this workspace"
        )
    token = (asset.asset_metadata or {}).get("page_access_token") or None
    return asset, token


def _fb_error_detail(e: MetaAPIError) -> str:
    """Safe client text for a failed Page publish.

    The raw Meta error is already logged by the caller. Keep the one hint
    that actually fixes the common failure: scopes are minted at OAuth time,
    so adding pages_manage_posts to the app does nothing until the Page is
    reconnected.
    """
    detail = "Meta rejected the post. Try again shortly."
    low = str(e).lower()
    if any(k in low for k in ("permission", "scope", "authorize", "oauth", "capability")):
        detail = (
            "Meta rejected the post: the app needs the pages_manage_posts "
            "permission, and the Page must be reconnected in Sayvors so the "
            "new scope lands in its token."
        )
    return detail


def _fb_post_out(p: dict) -> FacebookPostOut:
    """One feed row -> the posts shape, split by media kind.

    Carousel photos hide in attachments/subattachments{media}; a photo's URL
    sits under media.image.src, a video's under media.source, and an audio
    attachment only under source. Media is classified (never guessed from the
    URL): a video URL rendered as an <img> is a broken tile, and an audio URL
    was silently dropped before.
    """

    images: list[str] = []
    videos: list[str] = []
    audios: list[str] = []

    def _classify(media: dict, media_type: str | None) -> None:
        image = (media.get("image") or {}).get("src")
        source = media.get("source")
        kind = (media_type or "").lower()
        if kind in ("music", "audio"):
            if source:
                audios.append(source)
            return
        if kind == "video":
            if source:
                videos.append(source)
            return
        if image:
            images.append(image)
        elif source:
            # No image but a source: Graph means a playable file (video).
            videos.append(source)

    for a in ((p.get("attachments") or {}).get("data") or []):
        _classify(a.get("media") or {}, a.get("media_type"))
        for s in ((a.get("subattachments") or {}).get("data") or []):
            _classify(s.get("media") or {}, s.get("media_type"))
    return FacebookPostOut(
        id=p.get("id", ""),
        message=p.get("message"),
        permalink_url=p.get("permalink_url"),
        full_picture=p.get("full_picture"),
        from_name=((p.get("from") or {}).get("name")),
        like_count=int(((p.get("likes") or {}).get("summary") or {}).get("total_count") or 0),
        comments_count=int(((p.get("comments") or {}).get("summary") or {}).get("total_count") or 0),
        created_time=p.get("created_time"),
        images=images,
        videos=videos,
        audios=audios,
    )


@router.get("/facebook/{page_id}/automation")
async def get_facebook_automation(
    page_id: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """This Facebook Page's comment Autopilot switches."""
    from sqlalchemy import select

    from ...channels.models import Channel
    from .fb_automation import get_settings, settings_out

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "facebook",
                Channel.platform_user_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=404, detail="Facebook Page not found")
    return settings_out(await get_settings(db, channel.id), channel.id)


@router.put("/facebook/{page_id}/automation")
async def set_facebook_automation(
    page_id: str,
    body: InstagramAutomationIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update comment Autopilot for one Facebook Page (named fields only)."""
    from sqlalchemy import select

    from ...channels.models import Channel
    from .fb_automation import get_or_create_settings, settings_out

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id_of(user),
                Channel.platform == "facebook",
                Channel.platform_user_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=404, detail="Facebook Page not found")
    row = await get_or_create_settings(db, channel.id)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(row, field, value)
    await db.commit()
    await db.refresh(row)
    return settings_out(row, channel.id)


@router.get("/facebook/{page_id}/profile", response_model=FacebookProfileOut)
async def get_facebook_profile(
    page_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The tenant's OWN Page — name, link, follower counts, picture.

    Read-only: Meta exposes no profile-write API for Pages, so unlike
    WhatsApp there is no sibling PATCH. A short redis cache absorbs tab
    clicks; `refresh=1` bypasses it."""
    from .igcache import PROFILE_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .providers.base import MetaAPIError as _MetaAPIError

    asset, token = await _facebook_asset_or_404(db, user, page_id)
    if not token:
        raise HTTPException(
            status_code=403,
            detail="Facebook Page has no access token stored — reconnect Facebook.",
        )

    def _out(data: dict) -> FacebookProfileOut:
        return FacebookProfileOut(
            id=data.get("id") or asset.external_asset_id,
            name=data.get("name"),
            link=data.get("link"),
            profile_picture_url=((data.get("picture") or {}).get("data") or {}).get("url"),
            fan_count=int(data.get("fan_count") or 0),
            followers_count=int(data.get("followers_count") or 0),
        )

    if not refresh:
        cached = await _cache_get("fb_profile", page_id)
        if cached:
            return _out(cached)

    adapter = _service.get_adapter("facebook")
    try:
        data = await adapter.get_page_profile(page_id, token)
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)

    await _cache_set("fb_profile", page_id, data, PROFILE_TTL_SECONDS)
    return _out(data)


@router.get("/facebook/{page_id}/posts", response_model=FacebookPostsOut)
async def get_facebook_posts(
    page_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The Page's own recent posts for the grid. A Page with no posts is
    an empty list, not an error; `unavailable` is set only when the read
    itself could not be made (missing token, revoked scope). `refresh=1`
    bypasses the short redis cache."""
    from .igcache import LIST_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .providers.base import MetaAPIError as _MetaAPIError

    _asset, token = await _facebook_asset_or_404(db, user, page_id)
    if not token:
        return FacebookPostsOut(unavailable="Reconnect Facebook to see your Page posts.")

    if not refresh:
        cached = await _cache_get("fb_posts", page_id)
        if cached is not None:
            return FacebookPostsOut(**cached)

    adapter = _service.get_adapter("facebook")
    try:
        rows = await adapter.get_page_feed(page_id, token)
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)

    out = FacebookPostsOut(posts=[_fb_post_out(p) for p in rows])
    await _cache_set("fb_posts", page_id, out.model_dump(), LIST_TTL_SECONDS)
    return out


@router.get("/facebook/{page_id}/scheduled", response_model=FacebookScheduledOut)
async def get_facebook_scheduled(
    page_id: str,
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Posts the Page has queued for later. Empty means nothing is
    scheduled, not a failure; `refresh=1` bypasses the cache."""
    from .igcache import LIST_TTL_SECONDS, get as _cache_get, set as _cache_set
    from .providers.base import MetaAPIError as _MetaAPIError

    _asset, token = await _facebook_asset_or_404(db, user, page_id)
    if not token:
        return FacebookScheduledOut()

    if not refresh:
        cached = await _cache_get("fb_scheduled", page_id)
        if cached is not None:
            return FacebookScheduledOut(**cached)

    adapter = _service.get_adapter("facebook")
    try:
        rows = await adapter.get_scheduled_posts(page_id, token)
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)

    out = FacebookScheduledOut(
        posts=[
            FacebookScheduledPostOut(
                id=r.get("id", ""),
                scheduled_publish_time=r.get("scheduled_publish_time"),
            )
            for r in rows
        ]
    )
    await _cache_set("fb_scheduled", page_id, out.model_dump(), LIST_TTL_SECONDS)
    return out


@router.get("/facebook/video-url")
async def mint_facebook_video_url(
    url: str = Query(..., description="Meta CDN URL of the video to stream"),
    user: User = Depends(get_current_user),
):
    """Turn a Facebook CDN URL into a short-lived URL that plays in the app.

    Requires a session: only a signed-in tenant can ask for one, and the
    signature (not the session) is what the `<video>` element presents
    afterwards, because a media element cannot send our auth headers.

    Deliberately `get_current_user` and nothing more: this route never sees a
    Page, a tenant or a stored token — it signs a URL the caller already holds
    — so there is no cross-tenant record to authorize, and a `channels.view`
    dependency would only make the player's retry path fail on team-context
    resolution. The host allowlist bounds what an authenticated caller can use
    the proxy for.
    """
    try:
        target = _assert_video_url(url)
    except UnsafeUrlError as e:
        raise HTTPException(status_code=400, detail="That is not a Facebook video URL.")

    exp = int(time.time()) + _VIDEO_URL_TTL_SECONDS
    return {
        "url": f"/api/v1/meta/facebook/video?url={quote(target, safe='')}&exp={exp}&sig={_sign_video_url(target, exp)}",
        "expires_at": exp,
    }


@router.get("/facebook/video")
async def stream_facebook_video(
    request: Request,
    url: str = Query(...),
    exp: int = Query(...),
    sig: str = Query(...),
):
    """Stream a signed Meta CDN URL back to the browser, Range intact.

    No session dependency on purpose — a media element cannot attach our
    auth headers — so the HMAC over (target URL + expiry) is the whole
    authorization. It is unguessable, tied to one exact URL, and dies after
    an hour. The bytes themselves are fetched by open_pinned_stream, which
    enforces the Meta host allowlist, resolves the host once and dials that
    IP (no DNS-rebinding window), and re-does both on every redirect hop.
    """
    try:
        target = _assert_video_url(url)
    except UnsafeUrlError:
        raise HTTPException(status_code=400, detail="That is not a Facebook video URL.")

    expected = _sign_video_url(target, exp)
    # Compared as bytes: a hand-crafted `sig` with non-ASCII in it makes
    # compare_digest raise on str, which would answer 502 instead of 403.
    if exp < int(time.time()) or not hmac.compare_digest(
        expected.encode("ascii"), sig.encode("utf-8", "replace")
    ):
        raise HTTPException(status_code=403, detail="This video link has expired.")

    # Seeking is Range: without it the progress bar is decoration.
    range_header = request.headers.get("range")
    request_headers: list[tuple[bytes, bytes]] = [
        # Identity: httpcore relays bytes untouched, so asking for compression
        # would mean forwarding a content-encoding we do not declare.
        (b"accept-encoding", b"identity"),
        # Meta's edge refuses the default python-httpx agent before it looks at
        # the signature, so the fetch is made the way a browser would make it.
        (b"user-agent", _VIDEO_USER_AGENT.encode("ascii")),
    ]
    if range_header:
        request_headers.append((b"range", range_header.encode("latin-1")))

    try:
        stream = await asyncio.to_thread(
            open_pinned_stream,
            target,
            request_headers=request_headers,
            host_suffixes=_VIDEO_HOST_SUFFIXES,
            timeout=_VIDEO_TIMEOUT_SECONDS,
        )
    except UnsafeUrlError:
        # Only reachable from a redirect hop — the start URL was validated and
        # signed above — so Meta's edge sending us off-allowlist is upstream's
        # fault, not the caller's.
        raise HTTPException(
            status_code=502, detail="Facebook sent this video somewhere unexpected."
        )
    except Exception as e:
        logger.warning("facebook video proxy could not open %s: %s", target, e)
        raise HTTPException(status_code=502, detail="Could not fetch this video.")

    if stream.status >= 400:
        # 403/410 here means Meta's own signed URL aged out, not ours.
        await asyncio.to_thread(stream.close)
        raise HTTPException(status_code=502, detail="Facebook refused this video.")

    headers = {
        key: value
        for key, value in (
            (name.decode("latin-1").lower(), value.decode("latin-1"))
            for name, value in stream.headers
        )
        if key in _VIDEO_PASSTHROUGH_HEADERS
    }
    declared = headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _VIDEO_MAX_BYTES:
        await asyncio.to_thread(stream.close)
        raise HTTPException(status_code=413, detail="This video is too large to stream here.")

    async def _body():
        try:
            iterator = stream.iter_bytes()
            # One thread hop per chunk: the pinned socket is sync httpcore, and
            # reading it on the event loop would stall every other request.
            while True:
                chunk = await asyncio.to_thread(next, iterator, None)
                if chunk is None:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(stream.close)

    return StreamingResponse(
        _body(),
        status_code=stream.status,
        headers=headers,
        media_type=headers.get("content-type", "video/mp4"),
        # Belt and braces with the generator's own finally: a client that
        # disconnects before the first chunk must not leak the pinned pool.
        background=BackgroundTask(stream.close),
    )


@router.post("/facebook/{page_id}/posts/publish", response_model=FacebookPublishOut)
async def publish_facebook_post(
    page_id: str,
    body: FacebookPublishIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Publish to the tenant's OWN Page feed: a text post, a link post,
    or 1-10 photos (multi-photo becomes unpublished children + one feed
    post with attached_media). `schedule_at` turns any of these into a
    scheduled post — Meta requires 10 minutes to ~6 months ahead, and a
    scheduled photo ALWAYS schedules via /feed (unpublished children),
    never via /photos, so the response always carries a post id. A
    failure at any step surfaces as a 502 with Meta's message; there is
    no partial post."""
    from datetime import datetime, timezone

    _asset, token = await _facebook_asset_or_404(db, user, page_id)
    if not token:
        raise HTTPException(
            status_code=403,
            detail="Facebook Page has no access token stored — reconnect Facebook.",
        )

    message = (body.message or "").strip()
    urls = [str(u) for u in (body.image_urls or [])]
    if body.link and urls:
        raise HTTPException(
            status_code=422,
            detail="Attach either a link or photos — Facebook takes one or the other per post.",
        )
    if not message and not body.link and not urls:
        raise HTTPException(
            status_code=422,
            detail="Write a message first — an empty post has nothing to publish.",
        )

    schedule_ts: int | None = None
    if body.schedule_at is not None:
        when = body.schedule_at
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        delta = (when - datetime.now(timezone.utc)).total_seconds()
        if delta < 600 or delta > 183 * 86400:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Scheduled time must be between 10 minutes and about "
                    "6 months from now."
                ),
            )
        schedule_ts = int(when.timestamp())

    # Preflight only outside tests: the suite's graph captures stub the
    # adapter, and the urls in test bodies are fakes that answer nothing.
    if not settings.TESTING:
        for _url in urls:
            await _assert_media_fetchable(_url, what="Facebook")

    adapter = _service.get_adapter("facebook")
    photo_ids: list[str] = []
    try:
        if urls:
            if len(urls) == 1:
                photo = await adapter.publish_photo(
                    page_id, token, url=urls[0],
                    caption=message or None, published=schedule_ts is None,
                )
                if not photo.get("id"):
                    raise HTTPException(
                        status_code=502,
                        detail="Facebook accepted the photo but returned no id — nothing was published.",
                    )
                photo_ids = [photo["id"]]
                if schedule_ts is not None:
                    # Unpublished child: only /feed carries the schedule —
                    # and its response is the one with the post id.
                    resp = await adapter.publish_post(
                        page_id, token, message=message or None,
                        attached_media=photo_ids, scheduled_at=schedule_ts,
                    )
                    post_id = resp.get("id") or resp.get("post_id")
                else:
                    resp = photo
                    post_id = resp.get("post_id") or resp.get("id")
            else:
                children: list[str] = []
                for u in urls:
                    r = await adapter.publish_photo(
                        page_id, token, url=u, published=False,
                    )
                    if not r.get("id"):
                        raise HTTPException(
                            status_code=502,
                            detail="Facebook refused one of the photos — nothing was published.",
                        )
                    children.append(r["id"])
                photo_ids = children
                resp = await adapter.publish_post(
                    page_id, token, message=message or None,
                    attached_media=children, scheduled_at=schedule_ts,
                )
                post_id = resp.get("id") or resp.get("post_id")
        else:
            resp = await adapter.publish_post(
                page_id, token,
                message=message or None,
                link=str(body.link) if body.link else None,
                scheduled_at=schedule_ts,
            )
            post_id = resp.get("id") or resp.get("post_id")
    except MetaAPIError as e:
        logger.warning("Facebook publish failed for %s: %s", page_id, e)
        raise HTTPException(status_code=502, detail=_fb_error_detail(e))

    if not post_id:
        raise HTTPException(
            status_code=502,
            detail="Facebook accepted the post but returned no post id.",
        )
    await _record_hub_publish_jobs(
        db,
        tenant_id=tenant_id_of(user),
        platform="facebook",
        asset_id=page_id,
        entries=[{
            "method": "post",
            "caption": message,
            "media_url": urls[0] if urls else None,
            "media_type": "image" if urls else "text",
            "scheduled_at": (
                body.schedule_at.isoformat() if body.schedule_at is not None else None
            ),
            "result": {
                "provider": "facebook",
                "id": post_id,
                "photo_ids": photo_ids,
                "scheduled": schedule_ts is not None,
                "method": "post",
                "asset_id": page_id,
            },
        }],
    )
    return FacebookPublishOut(
        post_id=post_id, photo_ids=photo_ids, scheduled=schedule_ts is not None
    )


async def _fb_stored_comment_out(row) -> FacebookStoredCommentOut:
    from ..service import decrypt_message_content

    return FacebookStoredCommentOut(
        id=row.id,
        comment_id=row.platform_comment_id,
        parent_comment_id=row.parent_platform_comment_id,
        media_id=row.media_id,
        direction=row.direction,
        # Stored encrypted at rest; the UI must never show ciphertext.
        content=decrypt_message_content(row.content),
        author_id=row.author_id,
        author_name=row.author_name,
        like_count=row.like_count,
        hidden=row.hidden,
        status=row.status,
        error=row.error,
        sentiment=row.sentiment,
        platform_timestamp=row.platform_timestamp,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
    )


@router.get("/facebook/{page_id}/comments", response_model=FacebookCommentsOut)
async def list_facebook_comments(
    page_id: str,
    media_id: str | None = Query(None),
    limit: int = Query(100, le=200),
    refresh: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The comment inbox for this Page: stored comments on the Page's own
    posts (media_id holds the FB post id). Webhooks write rows as they arrive;
    ``refresh=1`` reconciles recent Page post comments from Graph so dropped
    deliveries are recovered idempotently."""
    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment, ContactProfile
    from .comment_sync import sync_facebook_comments

    asset, token = await _facebook_asset_or_404(db, user, page_id)
    tenant_id = tenant_id_of(user)

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "facebook",
                Channel.platform_user_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        return FacebookCommentsOut()
    if refresh:
        try:
            await sync_facebook_comments(
                db, channel=channel, asset=asset, token=token
            )
        except Exception as e:  # noqa: BLE001 - webhook rows remain readable
            logger.warning(
                "Facebook comment sync failed channel=%s: %s", channel.id, e
            )

    query = (
        select(ChannelComment)
        .where(ChannelComment.channel_id == channel.id)
        .order_by(ChannelComment.created_at.desc())
        .limit(limit)
    )
    if media_id:
        query = query.where(ChannelComment.media_id == media_id)
    rows = (await db.execute(query)).scalars().all()

    # The webhook usually carries the commenter's name, but when it
    # doesn't, fall back to the contact cache the DM pipeline maintains.
    missing = [
        r.author_id
        for r in rows
        if r.direction == "inbound" and r.author_id and not r.author_name
    ]
    names: dict[str, str] = {}
    if missing:
        profiles = (
            await db.execute(
                select(ContactProfile).where(
                    ContactProfile.tenant_id == tenant_id,
                    ContactProfile.platform == "facebook",
                    ContactProfile.contact_id.in_(missing),
                )
            )
        ).scalars().all()
        names = {p.contact_id: (p.name or p.username or "") for p in profiles}

    out = []
    for r in rows:
        item = await _fb_stored_comment_out(r)
        if not item.author_name and r.author_id:
            item.author_name = names.get(r.author_id) or None
        out.append(item)
    return FacebookCommentsOut(comments=out)


@router.post(
    "/facebook/{page_id}/comments/{comment_id}/replies",
    response_model=FacebookStoredCommentOut,
)
async def reply_to_facebook_comment(
    page_id: str,
    comment_id: str,
    body: FacebookCommentReplyIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reply to a comment on the Page's own post, from the Page.

    Send → store → realtime, in that order: the reply is public speech for
    the tenant's brand, so a Meta failure surfaces BOTH as a 502 and as a
    failed row in the thread (visible, retryable — never silently lost)."""
    import uuid

    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment
    from ...channels.realtime import publish_inbox_event
    from ..service import encrypt_message_content

    asset, token = await _facebook_asset_or_404(db, user, page_id)
    tenant_id = tenant_id_of(user)
    if not token:
        raise HTTPException(
            status_code=403,
            detail="Facebook Page has no access token stored — reconnect Facebook.",
        )

    parent = (
        await db.execute(
            select(ChannelComment).where(
                ChannelComment.platform_comment_id == comment_id,
            )
        )
    ).scalar_one_or_none()

    adapter = _service.get_adapter("facebook")
    try:
        provider_id = await adapter.reply_to_comment(comment_id, token, body.message)
    except MetaAPIError as e:
        if parent is not None:
            db.add(ChannelComment(
                id=str(uuid.uuid4()),
                channel_id=parent.channel_id,
                parent_platform_comment_id=comment_id,
                media_id=parent.media_id,
                direction="outbound",
                content=encrypt_message_content(body.message),
                status="failed",
                error=str(e)[:500],
            ))
            await db.commit()
        raise upstream_http_error(e, context="Meta comment action failed") from None

    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == tenant_id,
                Channel.platform == "facebook",
                Channel.platform_user_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        # Replying to a comment whose thread we never stored (webhook gap):
        # the channel row is what future comments of this Page hang off.
        channel = Channel(
            id=str(uuid.uuid4()),
            user_id=tenant_id,
            platform="facebook",
            platform_user_id=page_id,
            display_name=asset.name,
            status="active",
        )
        db.add(channel)
        await db.flush()

    row = ChannelComment(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        platform_comment_id=provider_id[:200] or None,
        parent_platform_comment_id=comment_id,
        media_id=parent.media_id if parent else None,
        direction="outbound",
        content=encrypt_message_content(body.message),
        status="sent",
    )
    db.add(row)
    await db.commit()
    await publish_inbox_event(tenant_id, {
        "type": "comment",
        "id": row.id,
        "channel_id": channel.id,
        "platform": "facebook",
        "comment_id": row.platform_comment_id,
        "parent_comment_id": comment_id,
        "media_id": row.media_id,
        "direction": "outbound",
        "content": body.message,
        "status": "sent",
        "created_at": row.created_at,
    })
    return await _fb_stored_comment_out(row)


@router.post(
    "/facebook/{page_id}/comments/{comment_id}/hide",
    response_model=FacebookCommentActionOut,
)
async def hide_facebook_comment(
    page_id: str,
    comment_id: str,
    body: FacebookCommentHideIn,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Hide or unhide a comment on the Page's own post.

    Meta's rule, not ours: a hidden comment stays visible to its author
    and their friends — it just leaves the public feed."""
    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment
    from ...channels.realtime import publish_inbox_event

    _asset, token = await _facebook_asset_or_404(db, user, page_id)
    if not token:
        raise HTTPException(
            status_code=403,
            detail="Facebook Page has no access token stored — reconnect Facebook.",
        )
    adapter = _service.get_adapter("facebook")
    missing = False
    try:
        await adapter.set_comment_hidden(comment_id, token, body.hidden)
    except MetaAPIError as e:
        if not meta_object_missing(e):
            raise upstream_http_error(e, context="Meta comment action failed") from None
        missing = True
        logger.info("Facebook comment %s no longer exists on Meta", comment_id[:32])

    row = (
        await db.execute(
            select(ChannelComment)
            .join(Channel, ChannelComment.channel_id == Channel.id)
            .where(
                ChannelComment.platform_comment_id == comment_id,
                Channel.user_id == tenant_id_of(user),
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        if missing:
            await _mark_comment_deleted(db, row, tenant_id_of(user), "facebook")
            return FacebookCommentActionOut(ok=True, hidden=body.hidden)
        row.hidden = body.hidden
        db.add(row)
        await db.commit()
        await publish_inbox_event(tenant_id_of(user), {
            "type": "comment_updated",
            "id": row.id,
            "channel_id": row.channel_id,
            "platform": "facebook",
            "hidden": row.hidden,
        })
    return FacebookCommentActionOut(ok=True, hidden=body.hidden)


@router.delete(
    "/facebook/{page_id}/comments/{comment_id}",
    response_model=FacebookCommentActionOut,
)
async def delete_facebook_comment(
    page_id: str,
    comment_id: str,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a comment on the Page's own post, permanently.

    The row keeps its place in the inbox history with deleted_at set —
    the tenant sees what was removed and when, not a hole in the thread."""
    from sqlalchemy import select

    from ...channels.models import Channel, ChannelComment

    _asset, token = await _facebook_asset_or_404(db, user, page_id)
    if not token:
        raise HTTPException(
            status_code=403,
            detail="Facebook Page has no access token stored — reconnect Facebook.",
        )
    adapter = _service.get_adapter("facebook")
    try:
        await adapter.delete_comment(comment_id, token)
    except MetaAPIError as e:
        if not meta_object_missing(e):
            raise upstream_http_error(e, context="Meta comment action failed") from None
        logger.info("Facebook comment %s already gone on Meta; marking deleted locally", comment_id[:32])

    row = (
        await db.execute(
            select(ChannelComment)
            .join(Channel, ChannelComment.channel_id == Channel.id)
            .where(
                ChannelComment.platform_comment_id == comment_id,
                Channel.user_id == tenant_id_of(user),
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        await _mark_comment_deleted(db, row, tenant_id_of(user), "facebook")
    return FacebookCommentActionOut(ok=True)


@router.post("/whatsapp/{phone_number_id}/profile-photo")
async def upload_profile_photo(
    phone_number_id: str,
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload a profile photo and set it on the WhatsApp business profile."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .credentials import decrypt_connection_token
    from .models import MetaAsset
    from .providers.base import MetaAPIError as _MetaAPIError

    asset = (
        await db.execute(
            select(MetaAsset)
            .options(selectinload(MetaAsset.connection))
            .where(
                MetaAsset.tenant_id == tenant_id_of(user),
                MetaAsset.provider == "whatsapp",
                MetaAsset.asset_type == "phone_number",
                MetaAsset.external_asset_id == phone_number_id,
            )
        )
    ).scalar_one_or_none()
    if asset is None:
        raise HTTPException(status_code=404, detail="Number not found for this account")
    token = decrypt_connection_token(asset.connection) if asset.connection else None
    if not token:
        raise HTTPException(status_code=409, detail="Reconnect WhatsApp — the access token is missing")

    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Photo must be under 5 MB")
    mime = file.content_type or "image/jpeg"
    if mime not in ("image/jpeg", "image/png"):
        raise HTTPException(status_code=400, detail="Only JPG or PNG images are allowed")

    # Resumable upload sessions are created against the owning WABA.
    waba_id = None
    if asset.parent_asset_id:
        parent = await db.get(MetaAsset, asset.parent_asset_id)
        waba_id = parent.external_asset_id if parent else None

    adapter = _service.get_adapter("whatsapp")
    try:
        await adapter.set_profile_photo(
            phone_number_id,
            token,
            content,
            mime,
            waba_id=waba_id,
            file_name=file.filename or "profile.jpg",
        )
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)

    stored_profile = (asset.asset_metadata or {}).get("business_profile") or {}
    try:
        data = await adapter.get_business_profile(phone_number_id, token)
    except _MetaAPIError:
        data = {}
    if not data:
        data = stored_profile
    synced_at = _persist_profile(asset, data)
    db.add(asset)
    await db.commit()
    return _profile_out(data, synced_at)


@router.post("/instagram/discover", response_model=MetaAssetListResponse)
async def discover_instagram(
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Discover IG accounts linked to the tenant's active Pages."""
    from .providers.base import MetaAPIError as _MetaAPIError

    try:
        rows = await _service.discover_instagram(db, tenant_id_of(user))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except _MetaAPIError as e:
        raise HTTPException(status_code=e.status_code, detail=e.public)
    return MetaAssetListResponse(assets=[_asset_out(a) for a in rows])


@router.get("/{provider}/assets", response_model=MetaAssetListResponse)
async def list_assets(
    provider: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if provider not in ("whatsapp", "facebook", "instagram"):
        raise HTTPException(status_code=404, detail="Unknown Meta provider")
    rows = await _service.list_assets(db, tenant_id_of(user), provider)
    return MetaAssetListResponse(assets=[_asset_out(a) for a in rows])


@router.post("/{provider}/assets/select", response_model=MetaAssetListResponse)
async def select_assets(
    provider: str,
    body: MetaAssetSelect,
    ctx: TenantContext = Depends(require_perm("channels.edit")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if provider not in ("whatsapp", "facebook", "instagram"):
        raise HTTPException(status_code=404, detail="Unknown Meta provider")
    try:
        rows = await _service.select_assets(db, tenant_id_of(user), provider, body.asset_ids)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return MetaAssetListResponse(assets=[_asset_out(a) for a in rows])


@router.post("/{provider}/validate", response_model=MetaValidateResponse)
async def validate_connection(
    provider: str,
    ctx: TenantContext = Depends(require_perm("channels.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if provider not in ("whatsapp", "facebook", "instagram"):
        raise HTTPException(status_code=404, detail="Unknown Meta provider")
    try:
        status, detail = await _service.validate_connection(db, tenant_id_of(user), provider)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    from datetime import datetime, timezone

    conn = await _service.get_connection(db, tenant_id_of(user), provider)
    return MetaValidateResponse(
        connection_id=conn.id if conn else "",
        status=status,
        detail=detail,
        checked_at=datetime.now(timezone.utc).isoformat(),
    )


@router.delete("/{provider}/disconnect")
async def disconnect(
    provider: str,
    revoke: bool = Query(False),
    delete_data: bool = Query(
        False,
        description="Permanently delete this provider's channels, messages and assets",
    ),
    ctx: TenantContext = Depends(require_perm("channels.remove")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if provider not in ("whatsapp", "facebook", "instagram"):
        raise HTTPException(status_code=404, detail="Unknown Meta provider")
    result = await _service.disconnect(
        db, tenant_id_of(user), provider, revoke=revoke, delete_data=delete_data
    )
    return {"disconnected": True, "provider": provider, **result}
