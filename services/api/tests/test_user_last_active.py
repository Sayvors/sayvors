"""Tenants accumulate a last_active_at timestamp on successful sign-in."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.modules.auth.service import login
from app.modules.users.models import User
from app.modules.users.schemas import LoginRequest
from app.security import hash_password

pytestmark = pytest.mark.asyncio


async def test_password_login_records_last_active_at(db):
    user = User(
        id="last-active-test-user",
        email="last-active@example.com",
        first_name="Last",
        last_name="Active",
        password_hash=hash_password("secret"),
        email_verified=True,
        onboarded=True,
    )
    db.add(user)
    await db.commit()

    body = LoginRequest(email="last-active@example.com", password="secret")
    result = await login(body, db, "pytest-agent", "127.0.0.1")

    assert "access_token" in result
    refreshed = await db.get(User, "last-active-test-user")
    assert refreshed is not None
    assert refreshed.last_active_at is not None
    assert refreshed.last_active_at <= datetime.now(timezone.utc)