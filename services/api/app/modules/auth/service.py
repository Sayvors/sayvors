from datetime import datetime, timedelta, timezone

from sqlalchemy import select, delete, update, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...security import (
    create_access_token,
    create_refresh_token,
    create_email_verification_token,
    create_password_reset_token,
    create_token_fingerprint,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)
from ..users.models import User
from .models import RefreshToken, EmailVerification, PasswordReset, LoginAttempt
from .schemas import (
    SignupRequest,
    LoginRequest,
    ForgotPasswordRequest,
    ResetPasswordRequest,
)
from .rate_limit import blacklist_token, is_token_blacklisted, store_session, delete_session, delete_all_sessions
from .events import (
    log_signup,
    log_login,
    log_login_failed,
    log_logout,
    log_password_reset,
    log_password_reset_request,
    log_email_verified,
    log_token_refresh,
    log_account_locked,
)
from ...modules.email.service import send_welcome_email


# A real bcrypt hash of a random value nobody knows. Verifying against it when
# the email is unknown keeps a failed login at the same cost as a real one, so
# response time cannot be used to enumerate accounts.
_DUMMY_PASSWORD_HASH = (
    "$2b$12$fYOQ6NA6qSnZv5VF/N0gd.MANourMv/1RpIJjEJklu2unDzrM0aUm"
)

# bcrypt reads at most 72 bytes. Longer passwords are refused at signup and
# reset (they would silently share a prefix), while login truncates for
# compatibility with hashes made before this check existed.
BCRYPT_MAX_BYTES = 72


def validate_password_length(password: str) -> None:
    if len((password or "").encode()) > BCRYPT_MAX_BYTES:
        raise ValueError(
            f"Password must be at most {BCRYPT_MAX_BYTES} bytes."
        )


# Signup must not reveal whether an email is registered. The same response is
# returned for a new account, an existing verified account and the rare
# duplicate-insert race; the mailbox owner gets the actionable email.
SIGNUP_GENERIC_MESSAGE = "Check your email to continue."
INVALID_OTP_MESSAGE = "Invalid or expired code."
INVALID_VERIFICATION_MESSAGE = "Invalid or expired verification token."


def _adopt_provider_avatar(user: User, provider: str, picture: str | None) -> None:
    """Record a provider snapshot without clobbering an explicit choice.

    `avatar_source is None` means the user never chose, so the first provider
    picture becomes the effective avatar. Once they pick a source (including
    "none"), a later sign-in only refreshes that provider's snapshot - a
    device upload must survive a Google login.
    """
    if not picture:
        return
    url = picture.strip()
    if not url:
        return
    field = "google_avatar_url" if provider == "google" else "facebook_avatar_url"
    setattr(user, field, url[:1000])
    if user.avatar_source in (None, provider):
        user.avatar_source = provider
        user.avatar_url = url[:1000]


async def _grant_trial(user: User, db: AsyncSession) -> None:
    """Start a new account on the free-trial plan with its one-time credit.

    Imported lazily so the auth module does not import the billing stack on
    every request. A billing failure must fail the signup: a user created with
    no credit would be unable to use any AI feature and would have no visible
    reason why.
    """
    from ..billing.service import grant_trial_credit

    await grant_trial_credit(user, db)


def _rotate_unproven_password(user: User) -> bool:
    """Discard a pending password that nobody has proved ownership of.

    Two paths leave a password on an account the email owner may not be the
    author of: a second signup targeting the same unverified email
    (``reregistered_at``), or a provider sign-in linking by email. Once the
    mailbox owner proves ownership (OTP, verification link, Google/Facebook),
    keeping the old password valid would let its author log in as them
    (signup pre-hijacking, 2026-12-08 audit H-4).

    ``token_version`` is bumped too, so any access or refresh token minted for
    the old credential dies. Verified accounts are untouched: there the email
    owner already proved ownership when they set the password.
    """
    import secrets

    if user.email_verified:
        return False
    user.password_hash = hash_password(secrets.token_urlsafe(32))
    user.token_version = (user.token_version or 0) + 1
    user.reregistered_at = None
    return True


async def _notify_existing_signup(user: User) -> None:
    """Send the mailbox owner an actionable email for a duplicate signup.

    The endpoint's response is identical either way; this is the only place
    that knows the account already exists, and it only tells the mailbox.
    """
    try:
        if user.email_verified:
            from ...modules.email.service import send_account_exists_email

            await send_account_exists_email(user.email, user.first_name or "there")
        else:
            # The account never finished verification; let the owner finish it
            # instead of leaving them with a dead-end signup page.
            from ...modules.email.service import send_otp_email

            await send_otp_email(user.email, "signup")
    except Exception:
        import logging

        logging.getLogger(__name__).warning(
            "Signup notice email failed for %s", user.email
        )


async def signup(body: SignupRequest, db: AsyncSession, user_agent: str, ip: str) -> dict:
    from ...core.emails import canonical_email

    validate_password_length(body.password)
    email = canonical_email(body.email)
    existing = await db.execute(select(User).where(User.email == email))
    user = existing.scalar_one_or_none()
    if user is not None:
        if not user.email_verified:
            # A second signup for the same pending email: the mailbox owner is
            # not necessarily whoever set the password. Record it so the next
            # email-ownership proof discards the unproven password (H-4).
            user.reregistered_at = datetime.now(timezone.utc)
            await db.commit()
        await _notify_existing_signup(user)
        return {"message": SIGNUP_GENERIC_MESSAGE}

    user = User(
        first_name=body.first_name,
        last_name=body.last_name,
        email=email,
        password_hash=hash_password(body.password),
        business_type=body.business_type,
        referral=body.referral,
        newsletter=body.newsletter,
        language=(body.language or "en").strip().lower()[:10] or "en",
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        # Two concurrent signups for the same address: the loser behaves
        # exactly like a duplicate, not like a 500.
        await db.rollback()
        user = (
            await db.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if user is None:
            raise
        await _notify_existing_signup(user)
        return {"message": SIGNUP_GENERIC_MESSAGE}

    await _grant_trial(user, db)
    raw_token = create_email_verification_token(user.id)
    verification = EmailVerification(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(verification)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        user = (
            await db.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if user is None:
            raise
        await _notify_existing_signup(user)
        return {"message": SIGNUP_GENERIC_MESSAGE}

    await log_signup(user.id, user.email, ip, user_agent[:200])

    # Gate sign-in on email verification: send the OTP now. A send failure
    # must not fail signup — the user can resend from login. No session is
    # issued here; verify_signup_otp issues one only after the code lands.
    try:
        from ...modules.email.service import send_otp_email

        await send_otp_email(user.email, "signup")
    except Exception:
        import logging

        logging.getLogger(__name__).warning("OTP email failed for %s", user.email)

    return {"message": SIGNUP_GENERIC_MESSAGE}


async def login(body: LoginRequest, db: AsyncSession, user_agent: str, ip: str) -> dict:
    from ...core.emails import canonical_email

    email = canonical_email(body.email)
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    # One bcrypt verification for every attempt: an unknown email checks a
    # fixed dummy hash, so response time never reveals whether the account
    # exists. The old flow returned early for a locked account (no bcrypt)
    # and skipped the hash entirely for an unknown one - both were oracles.
    matched = verify_password(
        body.password, user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    )

    # A lock is a speed bump for wrong guesses, never a door on the owner: a
    # correct password always proceeds. An attacker who could lock the account
    # otherwise denied the real owner access indefinitely (2026-12-08 audit).
    if user is None or not matched:
        # Only failures hit the login_attempts table - at scale, a row per
        # successful login is an insert firehose. Successes are already
        # recorded via log_login events.
        db.add(LoginAttempt(email=email, ip_address=ip, success=False))
        if user is not None:
            user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
            attempts = user.failed_login_attempts
            if attempts >= settings.MAX_LOGIN_ATTEMPTS:
                # Exponential backoff, capped at an hour. It slows down the
                # metadata an attacker sees; it cannot block the owner.
                excess = min(attempts - settings.MAX_LOGIN_ATTEMPTS, 6)
                seconds = min(
                    settings.LOCKOUT_MINUTES * 60 * (2 ** excess), 3600
                )
                user.locked_until = datetime.now(timezone.utc) + timedelta(
                    seconds=seconds
                )
                await log_account_locked(email, ip)
        await db.commit()
        await log_login_failed(email, ip, user_agent[:200], "invalid_credentials")
        # Identical for unknown, wrong and locked - nothing here may reveal
        # that an account exists.
        raise ValueError("Invalid email or password")

    # Suspension is checked only after the password proves ownership, so an
    # attacker cannot probe which accounts exist from the message.
    from ..users.status import suspension_message

    suspended = await suspension_message(db, user)
    if suspended:
        await log_login_failed(body.email, ip, user_agent[:200], "suspended")
        raise ValueError(suspended)

    if not user.email_verified:
        # Resend the OTP so the user is never stuck, then refuse sign-in.
        try:
            from ...modules.email.service import send_otp_email
            await send_otp_email(user.email, "signup")
        except Exception:
            pass
        raise ValueError("EMAIL_NOT_VERIFIED: verify the code sent to your email first.")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_active_at = datetime.now(timezone.utc)

    access_token = create_access_token(user.id, user.token_version or 0)
    refresh_raw = create_refresh_token(user.id)
    refresh = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(refresh_raw),
        fingerprint=create_token_fingerprint(user_agent, ip),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.JWT_REFRESH_EXPIRATION_HOURS),
        user_agent=user_agent[:500],
        ip_address=ip[:45],
    )
    # A successful sign-in is the owner saying "keep my account" — cancel a
    # pending personal-data deletion in the same transaction as the session.
    from ..users.account_deletion import cancel_pending

    await cancel_pending(db, user.id, commit=False)

    db.add(refresh)
    await db.commit()

    # Store session in Redis
    try:
        from ...modules.redis.client import get_redis
        redis = await get_redis()
        session_data = {"user_id": user.id, "ip": ip, "user_agent": user_agent[:200]}
        await store_session(user.id, user.id, session_data, settings.JWT_REFRESH_EXPIRATION_HOURS * 3600)
    except Exception:
        pass

    await log_login(user.id, user.email, ip, user_agent[:200])

    return {
        "access_token": access_token,
        "refresh_token": refresh_raw,
        "user": {
            "id": user.id,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "email_verified": user.email_verified,
            "onboarded": user.onboarded,
            "avatar_url": user.avatar_url,
        },
    }


async def _issue_session(user: User, db: AsyncSession, event: str,
                         user_agent: str, ip: str,
                         metadata: dict | None = None) -> dict:
    """Access + refresh tokens, refresh row, Redis session, auth event.
    The single session-issuance path shared by Google sign-in."""
    # Every way of signing in (Google, Facebook, OTP, signup) funnels here, so
    # the suspension gate lives here too - not only on the password login.
    from ..users.status import suspension_message

    suspended = await suspension_message(db, user)
    if suspended:
        raise ValueError(suspended)
    access_token = create_access_token(user.id, user.token_version or 0)
    refresh_raw = create_refresh_token(user.id)
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=hash_token(refresh_raw),
        fingerprint=create_token_fingerprint(user_agent, ip),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.JWT_REFRESH_EXPIRATION_HOURS),
        user_agent=user_agent[:500],
        ip_address=ip[:45],
    ))
    if event == "login":
        from ..users.account_deletion import cancel_pending

        await cancel_pending(db, user.id, commit=False)
    user.last_active_at = datetime.now(timezone.utc)
    await db.commit()

    try:
        from ...modules.redis.client import get_redis
        redis = await get_redis()
        session_data = {"user_id": user.id, "ip": ip, "user_agent": user_agent[:200]}
        await store_session(user.id, user.id, session_data,
                            settings.JWT_REFRESH_EXPIRATION_HOURS * 3600)
    except Exception:
        pass

    if event == "signup":
        await log_signup(user.id, user.email, ip, user_agent[:200], metadata=metadata)
    else:
        await log_login(user.id, user.email, ip, user_agent[:200], metadata=metadata)

    return {
        "access_token": access_token,
        "refresh_token": refresh_raw,
        "user": {
            "id": user.id,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "email_verified": user.email_verified,
            "onboarded": user.onboarded,
            "avatar_url": user.avatar_url,
        },
    }


async def _send_welcome_email(user: User) -> None:
    """Fire-and-forget greeting for brand-new social signups. Never fail signup."""
    try:
        await send_welcome_email(user.email, user.first_name or "there", user.language or "en")
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Welcome email failed for %s", user.email)


async def google_login(claims: dict, db: AsyncSession,
                       user_agent: str, ip: str) -> dict:
    """Find-or-create from verified Google claims; issue a session.

    Google's tokens are never stored — only the profile snapshot lands on the
    user row (google_sub / name / avatar_url).
    """
    import secrets as _secrets

    sub = claims["sub"]
    email = claims["email"].strip().lower()
    name = (claims.get("name") or "").strip()
    picture = claims.get("picture")
    first, _sep, last = name.partition(" ")
    if not first:
        first = email.split("@", 1)[0]
        last = ""

    try:
        event = "login"
        result = await db.execute(select(User).where(User.google_sub == sub))
        user = result.scalar_one_or_none()

        if user is None:
            result = await db.execute(
                select(User).where(func.lower(User.email) == email)
            )
            user = result.scalar_one_or_none()
            if user is not None:
                # Decision 1A: link — existing password account adopts Google.
                if user.google_sub is None:
                    user.google_sub = sub
                # Google proved email ownership; a password set on an
                # unverified account was never proved and must not survive the
                # link (H-4). Verified accounts keep theirs.
                _rotate_unproven_password(user)
                _adopt_provider_avatar(user, "google", picture)
            else:
                user = User(
                    first_name=first[:100],
                    last_name=last[:100],
                    email=email,
                    password_hash=hash_password(_secrets.token_urlsafe(32)),
                    email_verified=True,
                    onboarded=False,
                    google_sub=sub,
                )
                _adopt_provider_avatar(user, "google", picture)
                db.add(user)
                await db.flush()  # assign user.id before the refresh-token row
                await _grant_trial(user, db)
                event = "signup"
        else:
            if first:
                user.first_name = first[:100]
            if last:
                user.last_name = last[:100]
            _adopt_provider_avatar(user, "google", picture)

        result = await _issue_session(user, db, event, user_agent, ip,
                                      metadata={"via": "google"})
        if event == "signup":
            await _send_welcome_email(user)
        return result
    except IntegrityError:
        # Concurrent signup race: the row exists now — sign in with it.
        await db.rollback()
        result = await db.execute(select(User).where(User.google_sub == sub))
        user = result.scalar_one_or_none()
        if user is None:
            raise ValueError("Could not create account")
        return await _issue_session(user, db, "login", user_agent, ip,
                                    metadata={"via": "google"})


async def facebook_login(profile: dict, db: AsyncSession,
                         user_agent: str, ip: str) -> dict:
    """Find-or-create from a verified Facebook profile; issue a session.

    Mirrors google_login: Meta's tokens are never stored — only the profile
    snapshot lands on the user row (facebook_id / name / avatar_url).
    """
    import secrets as _secrets

    fb_id = profile["id"]
    email = profile["email"].strip().lower()
    name = (profile.get("name") or "").strip()
    picture = profile.get("picture")
    first, _sep, last = name.partition(" ")
    if not first:
        first = email.split("@", 1)[0]
        last = ""

    try:
        event = "login"
        result = await db.execute(select(User).where(User.facebook_id == fb_id))
        user = result.scalar_one_or_none()

        if user is None:
            result = await db.execute(
                select(User).where(func.lower(User.email) == email)
            )
            user = result.scalar_one_or_none()
            if user is not None:
                # Link — existing password account adopts Facebook.
                if user.facebook_id is None:
                    user.facebook_id = fb_id
                # Facebook proved email ownership: discard an unproven pending
                # password (H-4); verified accounts keep theirs.
                _rotate_unproven_password(user)
                _adopt_provider_avatar(user, "facebook", picture)
            else:
                user = User(
                    first_name=first[:100],
                    last_name=last[:100],
                    email=email,
                    password_hash=hash_password(_secrets.token_urlsafe(32)),
                    email_verified=True,
                    onboarded=False,
                    facebook_id=fb_id,
                )
                _adopt_provider_avatar(user, "facebook", picture)
                db.add(user)
                await db.flush()  # assign user.id before the refresh-token row
                await _grant_trial(user, db)
                event = "signup"
        else:
            if first:
                user.first_name = first[:100]
            if last:
                user.last_name = last[:100]
            _adopt_provider_avatar(user, "facebook", picture)

        result = await _issue_session(user, db, event, user_agent, ip,
                                      metadata={"via": "facebook"})
        if event == "signup":
            await _send_welcome_email(user)
        return result
    except IntegrityError:
        # Concurrent signup race: the row exists now — sign in with it.
        await db.rollback()
        result = await db.execute(select(User).where(User.facebook_id == fb_id))
        user = result.scalar_one_or_none()
        if user is None:
            raise ValueError("Could not create account")
        return await _issue_session(user, db, "login", user_agent, ip,
                                    metadata={"via": "facebook"})


async def refresh_tokens(
    refresh_token: str, db: AsyncSession, user_agent: str = "", ip: str = ""
) -> dict:
    try:
        payload = decode_token(refresh_token)
        if payload.get("type") != "refresh":
            raise ValueError("Invalid token type")

        # Check if token is blacklisted
        if await is_token_blacklisted(payload.get("jti", "")):
            raise ValueError("Token revoked")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Invalid refresh token")

    token_hash = hash_token(refresh_token)
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    )
    db_token = result.scalar_one_or_none()

    if not db_token:
        raise ValueError("Refresh token revoked or not found")

    # ── Reuse detection ─────────────────────────────────
    # A presented token that is already revoked means it was stolen/leaked:
    # the legitimate client moved on to the rotated token. Kill the whole
    # family (all sessions for this user) and force a fresh login.
    if db_token.revoked:
        user_id = db_token.user_id
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id)
            .values(revoked=True)
        )
        # Bumping the token generation kills every ACCESS token already
        # minted for this user - revoking refresh tokens alone would leave a
        # stolen access token valid for its remaining lifetime.
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(token_version=User.token_version + 1)
        )
        await db.commit()
        try:
            await delete_all_sessions(user_id)
        except Exception:
            pass
        await log_account_locked(payload.get("sub", user_id), ip or "unknown")
        raise ValueError("Refresh token reuse detected. All sessions revoked.")

    if db_token.expires_at < datetime.now(timezone.utc):
        raise ValueError("Refresh token expired")

    # A suspended workspace must not be able to mint new access tokens. The
    # token is revoked so a retry cannot slip through after reactivation
    # without a fresh login.
    from ..users.status import suspension_message

    user_row = (
        await db.execute(select(User).where(User.id == payload["sub"]))
    ).scalar_one_or_none()
    if user_row is None:
        raise ValueError("Invalid refresh token")
    suspended = await suspension_message(db, user_row)
    if suspended:
        db_token.revoked = True
        await db.commit()
        raise ValueError(suspended)

    # Keep "last active" fresh on token refresh (throttled to avoid a write on
    # every refresh tick).
    now = datetime.now(timezone.utc)
    if user_row.last_active_at is None or (now - user_row.last_active_at).total_seconds() > 300:
        user_row.last_active_at = now
    # ── Device (user-agent) check ───────────────────────
    # The token is bound to the device that received it. We compare the
    # user-agent stored on the row directly (IPs drift legitimately on mobile
    # networks, so IP is recorded but not enforced).
    if user_agent and db_token.user_agent and user_agent[:500] != db_token.user_agent:
        db_token.revoked = True
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == db_token.user_id)
            .values(revoked=True)
        )
        await db.commit()
        try:
            await delete_all_sessions(db_token.user_id)
        except Exception:
            pass
        raise ValueError("Session validation failed. Please log in again.")

    # ── Atomic rotation ─────────────────────────────────
    # Two requests presenting the same token (two tabs, a retry) must not both
    # mint a successor: the conditional UPDATE is the arbiter, and the loser
    # simply retries with the rotated cookie. The reuse branch above still
    # kills the family when a revoked token is presented later.
    claimed = await db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == db_token.id, RefreshToken.revoked.is_(False))
        .values(revoked=True)
    )
    if (claimed.rowcount or 0) == 0:
        await db.rollback()
        raise ValueError("Refresh token already used. Please try again.")
    try:
        ttl = int((db_token.expires_at - datetime.now(timezone.utc)).total_seconds())
        if ttl > 0:
            await blacklist_token(payload["jti"], ttl)
    except Exception:
        pass

    # Create new tokens
    user_id = payload["sub"]
    _ver = (await db.execute(select(User.token_version).where(User.id == user_id))).scalar_one_or_none()
    access_token = create_access_token(user_id, _ver or 0)
    new_refresh_raw = create_refresh_token(user_id)
    new_refresh = RefreshToken(
        user_id=user_id,
        token_hash=hash_token(new_refresh_raw),
        fingerprint=db_token.fingerprint,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.JWT_REFRESH_EXPIRATION_HOURS),
        user_agent=db_token.user_agent,
        ip_address=db_token.ip_address,
    )
    db.add(new_refresh)
    await db.commit()

    await log_token_refresh(user_id)

    return {
        "access_token": access_token,
        "refresh_token": new_refresh_raw,
    }


async def logout(refresh_token: str | None, user_id: str, all_devices: bool, db: AsyncSession,
               access_jti: str | None = None, access_ttl: int = 0):
    # G1: the presented access token dies with the session — blacklist its
    # jti for its remaining lifetime so it cannot outlive logout.
    if access_jti and access_ttl > 0:
        try:
            await blacklist_token(access_jti, access_ttl)
        except Exception:
            pass
    if all_devices:
        await db.execute(
            delete(RefreshToken).where(RefreshToken.user_id == user_id)
        )
        # Bump the token generation: every access token issued before this
        # moment is rejected by get_current_user, Redis or not.
        await db.execute(
            update(User).where(User.id == user_id).values(
                token_version=User.token_version + 1
            )
        )
        try:
            from ...modules.redis.client import get_redis
            redis = await get_redis()
            await delete_all_sessions(user_id)
        except Exception:
            pass
    elif refresh_token:
        token_hash = hash_token(refresh_token)
        await db.execute(
            delete(RefreshToken).where(
                RefreshToken.user_id == user_id,
                RefreshToken.token_hash == token_hash,
            )
        )
    await db.commit()
    await log_logout(user_id, all_devices)


async def _forgot_send_allowed(redis, email: str) -> bool:
    """Per-address cooldown + daily cap for reset mail.

    The per-IP limit stops one source; this stops a source rotating IPs from
    mailing the same victim repeatedly. A blocked resend leaves the previous
    reset link valid. Kept separate from OTP keys so the two flows cannot
    exhaust each other's budget.
    """
    normalized = email.strip().lower()
    cooldown_key = f"forgot:cooldown:{normalized}"
    allowed = await redis.set(
        cooldown_key, "1", ex=settings.FORGOT_RESEND_COOLDOWN_SECONDS, nx=True
    )
    if not allowed:
        return False
    daily_key = f"forgot:daily:{normalized}"
    count = await redis.incr(daily_key)
    if count == 1:
        await redis.expire(daily_key, 24 * 60 * 60)
    return count <= settings.FORGOT_DAILY_LIMIT


async def forgot_password(
    body: ForgotPasswordRequest, db: AsyncSession, ip: str, ua: str = ""
) -> str | None:
    import logging

    logger = logging.getLogger(__name__)
    try:
        from ...modules.redis.client import get_redis

        if not await _forgot_send_allowed(await get_redis(), body.email):
            await log_password_reset_request(
                body.email,
                ip,
                user_agent=ua,
                success=False,
                metadata={"throttled": True},
            )
            return None
    except Exception:
        # Abuse protection must not break recovery when Redis is unavailable;
        # the per-IP limit still applies.
        logger.warning("Forgot-password throttle unavailable; allowing send", exc_info=True)

    from ...core.emails import canonical_email

    email = canonical_email(body.email)
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        await log_password_reset_request(
            email, ip, user_agent=ua, success=True, metadata={"found": False}
        )
        return None

    raw_token = create_password_reset_token(user.id)
    # One live reset link per account: a new request invalidates older ones,
    # so a leaked earlier link cannot outlive the owner retrying.
    await db.execute(
        update(PasswordReset)
        .where(PasswordReset.user_id == user.id, PasswordReset.used.is_(False))
        .values(used=True)
    )
    reset = PasswordReset(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(reset)
    await db.commit()

    providers: list[str] = []
    if user.google_sub:
        providers.append("Google")
    if user.facebook_id:
        providers.append("Facebook")
    provider_note = None
    if providers:
        provider_note = "You can also sign in with " + " or ".join(providers) + ". Resetting your password will not remove those sign-in options."

    outbox_id: str | None = None
    email_error: str | None = None
    try:
        from ...modules.email.service import send_password_reset_email

        reset_url = f"{(settings.FRONTEND_URL or '').rstrip('/')}/reset-password?token={raw_token}"
        outbox_id = await send_password_reset_email(
            user.email, user.first_name or "there", reset_url, provider_note=provider_note
        )
    except Exception:
        logger.exception("Password-reset email enqueue failed for user_id=%s", user.id)
        email_error = "enqueue_failed"

    queued = bool(outbox_id)
    if not queued and email_error is None:
        email_error = "suppressed_or_not_queued"
        logger.warning(
            "Password-reset email not queued for user_id=%s reason=%s", user.id, email_error
        )

    await log_password_reset_request(
        body.email,
        ip,
        user_id=user.id,
        user_agent=ua,
        success=queued,
        metadata={
            "found": True,
            "email_verified": bool(user.email_verified),
            "providers": providers,
            "email_queued": queued,
            "outbox_id": outbox_id,
            "reason": email_error,
        },
    )

    try:
        from ...modules.admin.service import create_admin_notification

        if queued:
            await create_admin_notification(
                db,
                kind="security",
                severity="info",
                title="Password reset requested",
                body=f"{user.email} requested a password reset from {ip}.",
                href="/email",
            )
        else:
            await create_admin_notification(
                db,
                kind="security",
                severity="warn",
                title="Password reset email not queued",
                body=f"{user.email} requested a password reset from {ip}, but the email was not queued ({email_error}).",
                href="/email",
            )
    except Exception:
        logger.exception("Failed to create admin notification for password reset request user_id=%s", user.id)

    return raw_token


async def _geo_lookup(ip: str) -> str:
    """Best-effort "City, Region, Country" for an IP; never raises, 5s cap."""
    if not ip or ip in ("unknown", "testclient"):
        return "Unknown location"
    try:
        import httpx

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"https://ipwho.is/{ip}")
            data = resp.json()
        if not data.get("success", True):
            return "Unknown location"
        loc = ", ".join(
            p for p in (data.get("city"), data.get("region"), data.get("country")) if p
        )
        return loc or "Unknown location"
    except Exception:
        return "Unknown location"


def _describe_device(user_agent: str) -> str:
    """Human-readable device summary from a User-Agent (fixed strings only —
    the raw UA is attacker-controlled and never echoed into the email)."""
    ua = user_agent or ""
    if not ua.strip():
        return "Unknown device"

    browser = "Unknown browser"
    for needle, name in (
        ("Edg/", "Edge"),
        ("OPR/", "Opera"),
        ("Firefox/", "Firefox"),
        ("Chrome/", "Chrome"),
        ("Safari/", "Safari"),
    ):
        if needle in ua:
            browser = name
            break

    if "Windows" in ua:
        os_name = "Windows"
    elif "Android" in ua:
        os_name = "Android"
    elif "iPhone" in ua or "iPad" in ua:
        os_name = "iOS"
    elif "Mac OS X" in ua or "Macintosh" in ua:
        os_name = "macOS"
    elif "Linux" in ua:
        os_name = "Linux"
    else:
        os_name = "Unknown OS"

    if "iPad" in ua or "Tablet" in ua:
        device_type = "Tablet"
    elif "Mobile" in ua or "Android" in ua or "iPhone" in ua:
        device_type = "Mobile"
    else:
        device_type = "Desktop"

    return f"{browser} on {os_name} ({device_type})"


async def reset_password(body: ResetPasswordRequest, db: AsyncSession, ip: str, ua: str) -> bool:
    try:
        payload = decode_token(body.token)
        if payload.get("type") != "password_reset":
            raise ValueError("Invalid token type")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Invalid or expired reset token")

    token_hash = hash_token(body.token)
    # Atomic consume: two concurrent uses of the same link (or a replay) can
    # never both pass - one UPDATE claims the row.
    claimed = await db.execute(
        update(PasswordReset)
        .where(PasswordReset.token_hash == token_hash, PasswordReset.used.is_(False))
        .values(used=True)
    )
    if (claimed.rowcount or 0) == 0:
        raise ValueError("Invalid or expired reset token")
    db_reset = (
        await db.execute(
            select(PasswordReset).where(PasswordReset.token_hash == token_hash)
        )
    ).scalar_one()

    expires_at = db_reset.expires_at
    if expires_at.tzinfo is None:
        # SQLite (tests) returns naive timestamps; Postgres returns aware.
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise ValueError("Invalid or expired reset token")

    validate_password_length(body.password)
    user_result = await db.execute(select(User).where(User.id == payload["sub"]))
    user = user_result.scalar_one_or_none()
    if not user:
        raise ValueError("User not found")

    user.password_hash = hash_password(body.password)
    user.failed_login_attempts = 0
    user.locked_until = None
    # Possession of the reset token proves mailbox ownership.
    user.email_verified = True
    # G1: password change kills every prior access token generation.
    user.token_version = (user.token_version or 0) + 1

    await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
    # Any other live reset link for this account dies with this one.
    await db.execute(
        update(PasswordReset)
        .where(PasswordReset.user_id == user.id, PasswordReset.used.is_(False))
        .values(used=True)
    )
    await db.commit()

    # Delete all sessions
    try:
        from ...modules.redis.client import get_redis
        await delete_all_sessions(user.id)
    except Exception:
        pass

    await log_password_reset(user.id, user.email, ip=ip, ua=ua)

    # Security confirmation: time + IP + location + device. A send failure
    # must never undo or fail the reset that already committed above.
    try:
        from ...modules.email.service import send_password_reset_success_email

        await send_password_reset_success_email(
            user.email,
            user.first_name or "there",
            when=datetime.now(timezone.utc),
            ip=ip,
            location=await _geo_lookup(ip),
            device=_describe_device(ua),
        )
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "Password-reset success email failed for user_id=%s", user.id
        )

    try:
        from ...modules.admin.service import create_admin_notification

        await create_admin_notification(
            db,
            kind="security",
            severity="info",
            title="Password reset completed",
            body=f"{user.email} completed a password reset from {ip}.",
            href="/email",
        )
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "Failed to create admin notification for password reset completion user_id=%s", user.id
        )
    return True


async def verify_email(token: str, db: AsyncSession) -> bool:
    try:
        payload = decode_token(token)
    except Exception:
        raise ValueError(INVALID_VERIFICATION_MESSAGE) from None
    if payload.get("type") != "email_verify":
        raise ValueError(INVALID_VERIFICATION_MESSAGE)

    token_hash_val = hash_token(token)
    result = await db.execute(
        select(EmailVerification).where(
            EmailVerification.token_hash == token_hash_val,
            EmailVerification.used == False,
        )
    )
    db_verification = result.scalar_one_or_none()

    if db_verification is not None:
        expires_at = db_verification.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            # SQLite drops tzinfo; stored UTC is UTC.
            expires_at = expires_at.replace(tzinfo=timezone.utc)
    if (
        not db_verification
        or db_verification.expires_at is None
        or expires_at < datetime.now(timezone.utc)
    ):
        raise ValueError(INVALID_VERIFICATION_MESSAGE)

    db_verification.used = True

    user_result = await db.execute(select(User).where(User.id == payload["sub"]))
    user = user_result.scalar_one_or_none()
    if not user:
        raise ValueError(INVALID_VERIFICATION_MESSAGE)

    # Same rule as the OTP path: proving the mailbox discards a password that
    # a second signup left unproven (H-4).
    if user.reregistered_at is not None:
        _rotate_unproven_password(user)
    user.email_verified = True
    await db.commit()

    await log_email_verified(user.id, user.email)
    return True


async def verify_signup_otp(
    email: str, code: str, db: AsyncSession, user_agent: str = "", ip: str = ""
) -> dict:
    """Check the signup OTP, mark the user verified, and sign them in.

    Returns the same session payload as login() so the frontend can
    take the user straight to the dashboard.
    """
    from ...modules.email.service import verify_otp

    from ...core.emails import canonical_email

    email = canonical_email(email)
    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        raise ValueError(INVALID_OTP_MESSAGE)
    if user.email_verified:
        # This endpoint completes signup; it is not a login. Skipping the OTP
        # check for already-verified accounts (the old behavior) let anyone who
        # knew a verified user's email mint a full session with an arbitrary
        # code — an account-takeover bypass. Verified users sign in with their
        # password; the verify-otp page links there. The message is generic so
        # this endpoint cannot be used to test whether an email is registered.
        raise ValueError(INVALID_OTP_MESSAGE)
    if not await verify_otp(email, code):
        raise ValueError(INVALID_OTP_MESSAGE)
    just_verified = True
    # A second signup may have targeted this pending email: its password is
    # unproven, so proving the mailbox now discards it (H-4). The session
    # below is minted for the verified owner either way.
    if user.reregistered_at is not None:
        _rotate_unproven_password(user)
    user.email_verified = True
    user.last_active_at = datetime.now(timezone.utc)
    await log_email_verified(user.id, user.email)

    access_token = create_access_token(user.id, user.token_version or 0)
    refresh_raw = create_refresh_token(user.id)
    refresh = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(refresh_raw),
        fingerprint=create_token_fingerprint(user_agent, ip),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.JWT_REFRESH_EXPIRATION_HOURS),
        user_agent=user_agent[:500],
        ip_address=ip[:45],
    )
    db.add(refresh)
    await db.commit()

    try:
        from ...modules.redis.client import get_redis
        redis = await get_redis()
        session_data = {"user_id": user.id, "ip": ip, "user_agent": user_agent[:200]}
        await store_session(user.id, user.id, session_data, settings.JWT_REFRESH_EXPIRATION_HOURS * 3600)
    except Exception:
        pass

    await log_login(user.id, user.email, ip, user_agent[:200])

    if just_verified:
        # Greeting upon account creation (same branded format as OTP).
        # Never fail verification because the greeting failed.
        try:
            from ...modules.email.service import send_welcome_email

            await send_welcome_email(user.email, user.first_name or "there", user.language or "en")
        except Exception:
            import logging

            logging.getLogger(__name__).warning("Welcome email failed for %s", user.email)

    return {
        "access_token": access_token,
        "refresh_token": refresh_raw,
        "user": {
            "id": user.id,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "email_verified": user.email_verified,
            "onboarded": user.onboarded,
            "avatar_url": user.avatar_url,
        },
    }


async def get_user_sessions(user_id: str, db: AsyncSession) -> list[dict]:
    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked == False,
            RefreshToken.expires_at > datetime.now(timezone.utc),
        )
    )
    tokens = result.scalars().all()
    return [
        {
            "id": t.id,
            "device": t.user_agent,
            "ip": t.ip_address,
            "created_at": t.created_at.isoformat(),
        }
        for t in tokens
    ]


async def cleanup_expired_data(db: AsyncSession) -> dict:
    """Delete old login_attempts (>30d) and expired/revoked refresh_tokens (>7d).

    Deletes run in bounded batches so large tables never take long locks.
    Called on startup and by the periodic retention task (see events.py /
    main.py lifespan).
    """
    from ...config import settings as cfg

    now = datetime.now(timezone.utc)
    login_cutoff = now - timedelta(days=30)
    token_cutoff = now - timedelta(days=7)
    batch = cfg.RETENTION_DELETE_BATCH_SIZE

    # Delete old login attempts in batches
    login_deleted = 0
    while True:
        result = await db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.id.in_(
                    select(LoginAttempt.id)
                    .where(LoginAttempt.created_at < login_cutoff)
                    .limit(batch)
                )
            )
        )
        login_deleted += result.rowcount or 0
        await db.commit()
        if (result.rowcount or 0) < batch:
            break

    # Delete expired/old revoked refresh tokens in batches.
    # Revoked rows are kept for a grace period because refresh-token reuse
    # detection needs to observe them (presented-again revoked token => steal).
    token_deleted = 0
    while True:
        result = await db.execute(
            delete(RefreshToken).where(
                RefreshToken.id.in_(
                    select(RefreshToken.id)
                    .where(
                        (RefreshToken.expires_at < token_cutoff)
                        | (
                            (RefreshToken.revoked == True)  # noqa: E712
                            & (RefreshToken.created_at < token_cutoff)
                        )
                    )
                    .limit(batch)
                )
            )
        )
        token_deleted += result.rowcount or 0
        await db.commit()
        if (result.rowcount or 0) < batch:
            break

    # Email bodies and provider events carry addresses and content forever
    # otherwise. Same bounded-batch rule as above.
    from ..email.models import EmailEvent, EmailOutbox

    email_cutoff = now - timedelta(days=int(cfg.EMAIL_RETENTION_DAYS))
    email_deleted = 0
    for model in (EmailOutbox, EmailEvent):
        while True:
            result = await db.execute(
                delete(model).where(
                    model.id.in_(
                        select(model.id)
                        .where(model.created_at < email_cutoff)
                        .limit(batch)
                    )
                )
            )
            email_deleted += result.rowcount or 0
            await db.commit()
            if (result.rowcount or 0) < batch:
                break

    return {
        "login_attempts_deleted": login_deleted,
        "refresh_tokens_deleted": token_deleted,
        "emails_deleted": email_deleted,
    }


async def run_retention_loop() -> None:
    """Periodically purge expired auth data. Started from app lifespan."""
    import asyncio
    import logging

    from ...config import settings as cfg
    from ...database import async_session

    log = logging.getLogger(__name__)
    while True:
        await asyncio.sleep(cfg.RETENTION_CLEANUP_INTERVAL_SECONDS)
        try:
            async with async_session() as db:
                result = await cleanup_expired_data(db)
                if any(result.values()):
                    log.info("Retention cleanup: %s", result)
        except Exception as e:
            log.error("Retention cleanup failed: %s", e)
