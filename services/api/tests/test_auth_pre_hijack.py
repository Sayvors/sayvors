"""Signup pre-hijacking (H-4).

An attacker can register a victim's email with their own password. If the
victim then proves mailbox ownership (OTP, verification link, Google or
Facebook), the attacker's password must not survive. A password is only
discarded when the account is unverified AND the email was targeted by a
second signup (or the mailbox was proved through a provider), so a normal
signup keeps the password the user just chose.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.modules.users.models import User
from app.security import hash_password, verify_password

SIGNUP_URL = "/api/v1/auth/signup"
VERIFY_URL = "/api/v1/auth/verify-otp"
PENDING_PASSWORD = "Attacker123!"


@pytest.fixture
def allow_rate_limit(monkeypatch):
    import importlib

    router_module = importlib.import_module("app.modules.auth.router")

    async def _allow(key, max_requests, window_seconds):
        return True

    monkeypatch.setattr(router_module, "rate_limit", _allow)


@pytest.fixture
def email_spies(monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr("app.modules.email.service.send_otp_email", _noop)
    monkeypatch.setattr("app.modules.email.service.send_account_exists_email", _noop)


async def _seed(db, email="pending@sayvors.com", *, verified=False) -> User:
    user = User(
        email=email,
        first_name="Test",
        last_name="User",
        password_hash=hash_password(PENDING_PASSWORD),
        email_verified=verified,
    )
    db.add(user)
    await db.commit()
    return user


async def _second_signup(client, email: str):
    return client.post(SIGNUP_URL, json={
        "first_name": "Victim",
        "last_name": "Claim",
        "email": email,
        "password": "Victim123!",
        "newsletter": False,
    })


async def _reload(db, email: str) -> User:
    db.expire_all()
    return (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one()


@pytest.mark.asyncio
async def test_a_second_signup_marks_the_unverified_account(
    client, db, allow_rate_limit, email_spies
):
    user = await _seed(db)

    res = await _second_signup(client, user.email)

    assert res.status_code == 201
    # The response never reveals that the account already exists.
    assert res.json() == {"message": "Check your email to continue."}
    assert (await _reload(db, user.email)).reregistered_at is not None


@pytest.mark.asyncio
async def test_a_second_signup_leaves_a_verified_account_unmarked(
    client, db, allow_rate_limit, email_spies
):
    user = await _seed(db, "verified@sayvors.com", verified=True)

    await _second_signup(client, user.email)

    assert (await _reload(db, user.email)).reregistered_at is None


@pytest.mark.asyncio
async def test_otp_discards_a_password_left_unproven(
    client, db, allow_rate_limit, email_spies, monkeypatch
):
    user = await _seed(db)
    await _second_signup(client, user.email)

    async def _right_code(email, code):
        return True

    async def _no_welcome(email, name):
        return None

    monkeypatch.setattr("app.modules.email.service.verify_otp", _right_code)
    monkeypatch.setattr("app.modules.email.service.send_welcome_email", _no_welcome)

    res = client.post(VERIFY_URL, json={"email": user.email, "code": "424242"})

    assert res.status_code == 200
    reloaded = await _reload(db, user.email)
    assert reloaded.email_verified is True
    assert verify_password(PENDING_PASSWORD, reloaded.password_hash) is False
    assert reloaded.reregistered_at is None


@pytest.mark.asyncio
async def test_a_normal_signup_keeps_the_password_it_chose(
    client, db, allow_rate_limit, email_spies, monkeypatch
):
    """No second signup: the OTP flow must not cost the user their password."""
    user = await _seed(db, "normal@sayvors.com")

    async def _right_code(email, code):
        return True

    async def _no_welcome(email, name):
        return None

    monkeypatch.setattr("app.modules.email.service.verify_otp", _right_code)
    monkeypatch.setattr("app.modules.email.service.send_welcome_email", _no_welcome)

    res = client.post(VERIFY_URL, json={"email": user.email, "code": "424242"})

    assert res.status_code == 200
    reloaded = await _reload(db, user.email)
    assert reloaded.email_verified is True
    assert verify_password(PENDING_PASSWORD, reloaded.password_hash) is True


@pytest.mark.asyncio
async def test_a_verification_link_discards_a_password_left_unproven(
    client, db, allow_rate_limit, email_spies
):
    from app.modules.auth.models import EmailVerification
    from app.modules.auth.service import verify_email
    from app.security import create_email_verification_token, hash_token

    user = await _seed(db)
    await _second_signup(client, user.email)
    token = create_email_verification_token(user.id)
    db.add(EmailVerification(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    ))
    await db.commit()

    assert await verify_email(token, db) is True

    reloaded = await _reload(db, user.email)
    assert reloaded.email_verified is True
    assert verify_password(PENDING_PASSWORD, reloaded.password_hash) is False
