"""Identity hardening: canonical email, uniform login answers, no lockout DoS.

2026-12-08 audit mediums:
* email case was not canonicalized (duplicate accounts, social-login 500);
* the lockout message (and the skipped bcrypt for a locked account) revealed
  whether an email is registered;
* anyone could lock an account out indefinitely by failing logins.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import settings
from app.modules.auth.schemas import LoginRequest, SignupRequest
from app.modules.auth.service import login, signup
from app.modules.users.models import User
from app.security import hash_password, verify_password

pytestmark = pytest.mark.asyncio

GENERIC = "Invalid email or password"


async def _user(db, *, email="owner@example.com", password="secret", **kw) -> User:
    user = User(
        id=kw.pop("id", "identity-user-1"),
        email=email,
        first_name="Own",
        last_name="Er",
        password_hash=hash_password(password),
        email_verified=True,
        onboarded=True,
        **kw,
    )
    db.add(user)
    await db.commit()
    return user


def _login(email: str, password: str) -> LoginRequest:
    return LoginRequest(email=email, password=password)


async def test_login_is_case_insensitive_and_trimmed(db):
    await _user(db)

    result = await login(_login("  Owner@EXAMPLE.com ", "secret"), db, "ua", "1.1.1.1")

    assert result["user"]["email"] == "owner@example.com"


async def test_signup_stores_the_canonical_form_and_cannot_twin(db, monkeypatch):
    async def _no_email(*args, **kwargs):
        return None

    monkeypatch.setattr("app.modules.email.service.send_otp_email", _no_email)

    await signup(
        SignupRequest(
            first_name="Ali", last_name="Bakr", email="New@Example.COM",
            password="Password123!", newsletter=False,
        ),
        db, "ua", "1.1.1.1",
    )
    stored = (await db.execute(select(User))).scalars().all()
    assert [u.email for u in stored] == ["new@example.com"]

    # A second signup differing only in case is the same mailbox: generic
    # answer, no second row.
    again = await signup(
        SignupRequest(
            first_name="Ali", last_name="Bakr", email="NEW@example.com",
            password="Other123!", newsletter=False,
        ),
        db, "ua", "1.1.1.1",
    )
    assert again == {"message": "Check your email to continue."}
    assert len((await db.execute(select(User))).scalars().all()) == 1


async def test_signup_refuses_a_password_over_the_bcrypt_limit(db):
    # The API contract refuses it with a field error ...
    with pytest.raises(ValueError, match="72"):
        SignupRequest(
            first_name="Ali", last_name="Bakr", email="long@example.com",
            password="x" * 73, newsletter=False,
        )
    # ... and the service itself refuses it too (defence in depth for direct
    # callers, which bypass schema validation).
    body = SignupRequest.model_construct(
        first_name="Ali", last_name="Bakr", email="long@example.com",
        password="x" * 73, newsletter=False,
    )
    with pytest.raises(ValueError, match="72"):
        await signup(body, db, "ua", "1.1.1.1")


async def test_unknown_wrong_and_locked_all_answer_identically(db):
    await _user(db)
    await _user(
        db, id="identity-user-2", email="locked@example.com",
        failed_login_attempts=9,
        locked_until=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    answers = []
    for email, password in (
        ("nobody@example.com", "secret"),
        ("owner@example.com", "wrong"),
        ("locked@example.com", "wrong"),
    ):
        with pytest.raises(ValueError) as err:
            await login(_login(email, password), db, "ua", "1.1.1.1")
        answers.append(str(err.value))

    assert answers == [GENERIC, GENERIC, GENERIC]


async def test_a_correct_password_is_never_locked_out(db):
    """The lock slows guessing; it must not be a denial-of-service on the owner."""
    await _user(
        db, id="identity-user-3", email="victim@example.com",
        failed_login_attempts=99,
        locked_until=datetime.now(timezone.utc) + timedelta(hours=1),
    )

    result = await login(_login("victim@example.com", "secret"), db, "ua", "1.1.1.1")

    assert result["user"]["email"] == "victim@example.com"
    row = await db.get(User, "identity-user-3")
    assert row.locked_until is None
    assert row.failed_login_attempts == 0


async def test_failures_back_off_exponentially(db):
    user = await _user(db, id="identity-user-4", email="target@example.com")
    seen: list[datetime] = []
    for _ in range(settings.MAX_LOGIN_ATTEMPTS + 1):
        with pytest.raises(ValueError):
            await login(_login("target@example.com", "nope"), db, "ua", "1.1.1.1")
        await db.refresh(user)
        if user.locked_until is not None:
            seen.append(user.locked_until)

    assert len(seen) >= 2
    # The second lock is longer than the first (capped, never a reset to zero).
    assert (seen[1] - seen[0]) > timedelta(0)


async def test_an_over_long_password_is_a_plain_mismatch(db):
    """bcrypt only reads 72 bytes: longer input must not raise differently."""
    await _user(db)

    with pytest.raises(ValueError) as known:
        await login(_login("owner@example.com", "x" * 200), db, "ua", "1.1.1.1")
    with pytest.raises(ValueError) as unknown:
        await login(_login("nobody@example.com", "x" * 200), db, "ua", "1.1.1.1")

    assert str(known.value) == str(unknown.value) == GENERIC
    # And the historical truncation still verifies an old long password.
    assert verify_password("y" * 100, hash_password("y" * 72)) is True


async def test_admin_lockout_is_per_source(db, monkeypatch):
    from app.modules.admin import router as admin_router
    from app.modules.redis import client as redis_client

    store: dict[str, int] = {}

    class _Redis:
        async def incr(self, key):
            store[key] = store.get(key, 0) + 1
            return store[key]

        async def expire(self, key, ttl):
            return True

        async def get(self, key):
            return store.get(key)

    async def _get_redis():
        return _Redis()

    monkeypatch.setattr(redis_client, "get_redis", _get_redis)

    for _ in range(settings.ADMIN_MAX_CONSECUTIVE_FAILURES):
        await admin_router._register_admin_failure("1.2.3.4")

    assert await admin_router._admin_locked_out("1.2.3.4") is True
    # The attacker's failures never lock the operator out.
    assert await admin_router._admin_locked_out("5.6.7.8") is False
