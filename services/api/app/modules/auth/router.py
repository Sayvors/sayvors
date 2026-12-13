from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_current_user, get_db
from ...security import generate_csrf_token, verify_google_id_token, verify_facebook_token
from ..auth.rate_limit import rate_limit
from .schemas import (
    SignupRequest,
    LoginRequest,
    GoogleVerifyRequest,
    FacebookVerifyRequest,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
    VerifyOtpRequest,
    LogoutRequest,
)
from .service import (
    signup,
    login,
    google_login,
    facebook_login,
    refresh_tokens,
    logout,
    forgot_password,
    reset_password,
    verify_email,
    verify_signup_otp,
    get_user_sessions,
    INVALID_OTP_MESSAGE,
    INVALID_VERIFICATION_MESSAGE,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _set_csrf_cookie(response: Response, token: str | None = None) -> str:
    """Mint the double-submit CSRF cookie the SPA sends back as X-CSRF-Token."""
    domain = settings.COOKIE_DOMAIN or None
    if domain:
        # One-shot transition: drop the pre-domain host-only cookie so it
        # can never shadow the shared one.
        response.delete_cookie(settings.CSRF_COOKIE_NAME, path="/")
    csrf_token = token or generate_csrf_token()
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_COOKIE_MAX_AGE,
        path="/",
        domain=domain,
    )
    return csrf_token


def _set_session_cookies(response: Response, refresh_token: str, access_token: str | None = None) -> None:
    """Refresh + access (+ CSRF) cookies, shared across the parent domain when configured.

    Access token is httpOnly so JavaScript cannot read it — G2 fix: no token
    in JSON body, no token accessible to XSS.
    """
    domain = settings.COOKIE_DOMAIN or None
    if domain:
        response.delete_cookie(settings.REFRESH_COOKIE_NAME, path="/")
        response.delete_cookie(settings.ACCESS_COOKIE_NAME, path="/")
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_COOKIE_MAX_AGE,
        path="/",
        domain=domain,
    )
    if access_token:
        response.set_cookie(
            key=settings.ACCESS_COOKIE_NAME,
            value=access_token,
            httponly=True,
            secure=settings.COOKIE_SECURE,
            samesite=settings.COOKIE_SAMESITE,
            max_age=settings.ACCESS_COOKIE_MAX_AGE,
            path="/",
            domain=domain,
        )
    _set_csrf_cookie(response)


def _clear_session_cookies(response: Response) -> None:
    """Remove refresh, access, and CSRF cookies (host-only + shared domain)."""
    response.delete_cookie(settings.REFRESH_COOKIE_NAME, path="/")
    response.delete_cookie(settings.ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(settings.CSRF_COOKIE_NAME, path="/")
    if settings.COOKIE_DOMAIN:
        response.delete_cookie(settings.REFRESH_COOKIE_NAME, path="/", domain=settings.COOKIE_DOMAIN)
        response.delete_cookie(settings.ACCESS_COOKIE_NAME, path="/", domain=settings.COOKIE_DOMAIN)
        response.delete_cookie(settings.CSRF_COOKIE_NAME, path="/", domain=settings.COOKIE_DOMAIN)


def _ip_in_trusted_proxy(ip: str) -> bool:
    """Check whether a peer IP matches a configured trusted proxy (IP or CIDR)."""
    import ipaddress

    if not ip or ip == "unknown":
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in settings.TRUSTED_PROXIES:
        try:
            if addr in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request) -> str:
    """Resolve the real client IP.

    Forwarded headers (X-Forwarded-For / X-Real-IP) are only trusted when the
    direct peer is a configured trusted proxy — otherwise any client could
    spoof them to bypass IP-based rate limits. When trusted, we take the
    rightmost XFF entry (the one added by our closest trusted proxy), not the
    leftmost (fully client-controlled).
    """
    peer = request.client.host if request.client else ""
    if not _ip_in_trusted_proxy(peer):
        return peer or "unknown"

    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        # Rightmost entry was appended by the closest trusted proxy.
        return forwarded_for.split(",")[-1].strip()
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()
    return peer or "unknown"


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup_endpoint(
    body: SignupRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    if not await rate_limit(f"signup:{ip}", 60, 60):
        raise HTTPException(status_code=429, detail="Too many signup attempts. Try again later.")

    # Same status and body for a new account, an existing account and the
    # concurrent-insert race. No session is issued until verify-otp succeeds.
    return await signup(body, db, user_agent, ip)


@router.post("/login")
async def login_endpoint(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    from ...core.emails import canonical_email

    if not await rate_limit(f"login:ip:{ip}", 100, 60):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
    if not await rate_limit(f"login:user:{canonical_email(body.email)}", 100, 60):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")

    try:
        result = await login(body, db, user_agent, ip)
    except ValueError as e:
        if str(e).startswith("EMAIL_NOT_VERIFIED"):
            raise HTTPException(
                status_code=403,
                detail={"code": "email_not_verified", "message": str(e).split(": ", 1)[-1]},
            )
        raise HTTPException(status_code=401, detail=str(e))

    refresh_token = result.pop("refresh_token")
    access_token = result.pop("access_token", None)
    _set_session_cookies(response, refresh_token, access_token)

    return {"user": result["user"]}


@router.post("/refresh")
async def refresh_endpoint(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    refresh_token: str | None = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
):
    if not refresh_token:
        raise HTTPException(status_code=401, detail="No refresh token")

    ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    if not await rate_limit(f"refresh:{ip}", 100, 60):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")

    try:
        result = await refresh_tokens(refresh_token, db, user_agent=user_agent, ip=ip)
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))

    new_refresh = result.pop("refresh_token")
    access_token = result.pop("access_token", None)
    _set_session_cookies(response, new_refresh, access_token)

    return {"message": "Refreshed"}


@router.post("/logout")
async def logout_endpoint(
    request: Request,
    response: Response,
    body: LogoutRequest | None = None,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    refresh_cookie: str | None = Cookie(default=None, alias=settings.REFRESH_COOKIE_NAME),
    access_cookie: str | None = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
):
    # G1: extract the presented access token's jti + remaining TTL so
    # logout blacklists it — a stolen access token must not survive logout.
    # The SPA keeps both tokens in httpOnly cookies (never readable by JS), so
    # the cookie is read too: otherwise logout blacklisted nothing for the
    # actual product and the refresh cookie kept rotating (H-5 audit).
    # Never fail the logout itself because of this best-effort step.
    _jti, _ttl = None, 0
    try:
        from datetime import datetime, timezone as _tz
        from ...security import decode_token as _decode

        _auth = request.headers.get("authorization", "")
        _presented = (
            _auth[7:].strip() if _auth.lower().startswith("bearer ") else access_cookie
        )
        if _presented:
            _payload = _decode(_presented)
            if _payload.get("type") == "access" and _payload.get("sub") == user.id:
                _jti = _payload.get("jti")
                _ttl = max(0, int(_payload.get("exp", 0)) - int(datetime.now(_tz.utc).timestamp()))
    except Exception:
        pass
    # The refresh token is the session: it comes from the body for API clients
    # and from the httpOnly cookie for the browser.
    _refresh = (body.refresh_token if body else None) or refresh_cookie
    await logout(_refresh, user.id, bool(body and body.all_devices), db,
                 access_jti=_jti, access_ttl=_ttl)
    _clear_session_cookies(response)
    return {"message": "Logged out"}


@router.post("/csrf-token")
async def csrf_token_endpoint(response: Response):
    csrf_token = _set_csrf_cookie(response)
    return {"csrf_token": csrf_token}


@router.post("/forgot-password")
async def forgot_password_endpoint(
    body: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ip = get_client_ip(request)
    if not await rate_limit(f"forgot:{ip}", 10, 60):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")

    ua = request.headers.get("user-agent", "")
    await forgot_password(body, db, ip, ua=ua)
    # Email is sent inside forgot_password(); keep the response generic
    # so account existence is never revealed.
    return {"message": "If email exists, a reset link has been sent"}


@router.post("/reset-password")
async def reset_password_endpoint(
    body: ResetPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ip = get_client_ip(request)
    if not await rate_limit(f"reset:{ip}", 10, 60):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")
    
    ua = request.headers.get("user-agent", "")

    try:
        await reset_password(body, db, ip=ip, ua=ua)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"message": "Password reset successful"}


@router.post("/google/verify")
async def google_verify_endpoint(
    body: GoogleVerifyRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Sign in / sign up / link via a Google Identity Services ID token.

    The token is verified server-side (signature, audience, expiry, verified
    email); Google's tokens are discarded and only the profile snapshot is
    stored. Session issuance is identical to password login."""
    ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    if not await rate_limit(f"google:{ip}", 30, 60):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(
            status_code=503,
            detail="Google Sign-In not configured. Set GOOGLE_CLIENT_ID in .env",
        )

    try:
        claims = verify_google_id_token(body.id_token)
    except ValueError as e:
        if str(e) == "unverified_email":
            raise HTTPException(
                status_code=400,
                detail="Google account email is not verified.",
            )
        raise HTTPException(status_code=401, detail="Google sign-in failed")

    try:
        result = await google_login(claims, db, user_agent, ip)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    refresh_token = result.pop("refresh_token")
    access_token = result.pop("access_token", None)
    _set_session_cookies(response, refresh_token, access_token)
    return result


@router.post("/verify-email")
async def verify_email_endpoint(
    body: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        await verify_email(body.token, db)
    except ValueError:
        raise HTTPException(status_code=400, detail=INVALID_VERIFICATION_MESSAGE) from None
    return {"message": "Email verified successfully"}


@router.post("/facebook/verify")
async def facebook_verify_endpoint(
    body: FacebookVerifyRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Sign in / sign up / link via a Facebook Login user token.

    The token is verified server-side (debug_token app check + profile fetch);
    Meta's tokens are discarded and only the profile snapshot is stored.
    Session issuance is identical to password/Google login."""
    ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    if not await rate_limit(f"facebook:{ip}", 30, 60):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    if not settings.facebook_login_app_id:
        raise HTTPException(
            status_code=503,
            detail="Facebook Sign-In not configured. Set META_LOGIN_APP_ID in .env",
        )

    try:
        # verify_facebook_token uses blocking httpx: run it off the event loop
        # so one Facebook sign-in cannot stall every other request.
        import asyncio

        profile = await asyncio.to_thread(verify_facebook_token, body.access_token)
    except ValueError as e:
        if str(e) == "unverified_email":
            raise HTTPException(
                status_code=400,
                detail="No verified email on this Facebook account.",
            )
        raise HTTPException(status_code=401, detail="Facebook sign-in failed")

    try:
        result = await facebook_login(profile, db, user_agent, ip)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    refresh_token = result.pop("refresh_token")
    access_token = result.pop("access_token", None)
    _set_session_cookies(response, refresh_token, access_token)
    return result


@router.post("/verify-otp")
async def verify_otp_endpoint(
    body: VerifyOtpRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    if not await rate_limit(f"verify-otp:{ip}", 60, 60):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    try:
        result = await verify_signup_otp(str(body.email), body.code, db, user_agent, ip)
    except ValueError:
        raise HTTPException(status_code=400, detail=INVALID_OTP_MESSAGE) from None

    refresh_token = result.pop("refresh_token")
    access_token = result.pop("access_token", None)
    _set_session_cookies(response, refresh_token, access_token)
    return result


@router.get("/me")
async def me(user=Depends(get_current_user)):
    return {
        "id": user.id,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "email_verified": user.email_verified,
        "onboarded": user.onboarded,
        "avatar_url": user.avatar_url,
        "theme": user.theme or "light",
        "language": user.language or "en",
        "country": user.country,
        "created_at": user.created_at.isoformat(),
    }


class UpdateMeRequest(BaseModel):
    """Whitelisted, typed self-profile update (no raw dict / setattr)."""
    onboarded: bool | None = None
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)


@router.patch("/me")
async def update_me(body: UpdateMeRequest, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    update_data = body.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No valid fields to update")
    for field, value in update_data.items():
        setattr(user, field, value)
    db.add(user)
    await db.commit()
    return {"message": "Updated"}


@router.get("/sessions")
async def sessions(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    sessions = await get_user_sessions(user.id, db)
    return {"sessions": sessions}
