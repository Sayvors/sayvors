"""Google connect: team permission and tenant ownership (H-8).

2026-12-08 audit: the connect flow skipped ``channels.connect`` and stored the
channels under the employee's own user id, so a viewer could bind an account
and a departed employee kept access outside the owner's plan and visibility.
"""
import pytest
from sqlalchemy import select

from app.modules.channels.models import Channel
from app.modules.users.models import User


async def _seed_team(db) -> tuple[User, User]:
    from app.modules.team.models import TeamMember, TeamRole

    owner = User(id="owner-1", email="owner@sayvors.com", first_name="Own",
                 last_name="Er", password_hash="x", email_verified=True)
    employee = User(id="emp-1", email="emp@sayvors.com", first_name="Em",
                    last_name="P", password_hash="x", email_verified=True,
                    tenant_id="owner-1")
    viewer_role = TeamRole(id="role-viewer", tenant_id="owner-1", name="Viewer",
                           is_system=True, permissions=["channels.view"])
    db.add_all([owner, employee, viewer_role])
    await db.flush()
    db.add(TeamMember(id="tm-1", tenant_id="owner-1", user_id="emp-1",
                      email="emp@sayvors.com", role_id="role-viewer", status="active"))
    await db.commit()
    return owner, employee


@pytest.mark.asyncio
async def test_a_viewer_cannot_mint_a_connect_ticket(client, db):
    from app.core.deps import get_current_user
    from app.main import app

    _owner, employee = await _seed_team(db)
    app.dependency_overrides[get_current_user] = lambda: employee

    res = client.post("/api/v1/channels/google/connect-ticket")

    assert res.status_code == 403


@pytest.mark.asyncio
async def test_the_owner_can_mint_a_connect_ticket(client, db):
    owner, _employee = await _seed_team(db)
    from app.core.deps import get_current_user
    from app.main import app

    app.dependency_overrides[get_current_user] = lambda: owner

    res = client.post("/api/v1/channels/google/connect-ticket")

    assert res.status_code == 200
    assert res.json()["ticket"]


@pytest.mark.asyncio
async def test_a_callback_from_an_employee_creates_the_channel_for_the_tenant(
    client, db, monkeypatch
):
    """The employee clicks connect; the row must belong to the owner tenant."""
    from app.modules.channels import google_reviews, router as channels_router

    owner, employee = await _seed_team(db)

    async def _exchange(code, redirect_uri):
        return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

    async def _accounts(token):
        return [{"name": "accounts/acc-1", "accountName": "Acme"}]

    async def _locations(self, account_id):
        return [{
            "name": "locations/loc-1", "title": "Branch",
            "metadata": {"placeId": "p1", "mapsUri": "https://maps/1"},
        }]

    async def _attrs(self, location_id):
        return {}

    async def _close(self):
        return None

    monkeypatch.setattr(google_reviews, "exchange_code", _exchange)
    monkeypatch.setattr(google_reviews, "list_accounts", _accounts)
    monkeypatch.setattr(google_reviews.GoogleReviewsClient, "list_locations", _locations)
    monkeypatch.setattr(google_reviews.GoogleReviewsClient, "get_attributes", _attrs)
    monkeypatch.setattr(google_reviews.GoogleReviewsClient, "close", _close)

    from app.modules.channels.oauth_binding import new_binding

    nonce, browser_hash = new_binding()
    state = channels_router._google_oauth_state(employee.id, None, browser_hash)
    client.cookies.set("oauth_bind_google", nonce)

    res = client.get(
        f"/api/v1/channels/google/callback?code=c&state={state}",
        follow_redirects=False,
    )

    assert res.status_code in (302, 307)
    row = (
        await db.execute(
            select(Channel).where(Channel.platform == "google_reviews")
        )
    ).scalar_one()
    assert row.user_id == owner.id
    assert row.user_id != employee.id


@pytest.mark.asyncio
async def test_a_denied_account_list_says_permission_denied(client, db, monkeypatch):
    """A real refusal must not read as 'try again in a minute'."""
    from app.modules.channels import google_reviews, router as channels_router
    from app.modules.channels.google_reviews import GoogleReviewsError
    from app.modules.channels.oauth_binding import new_binding

    owner, _employee = await _seed_team(db)

    async def _exchange(code, redirect_uri):
        return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

    async def _accounts(token):
        raise GoogleReviewsError("denied", 403)

    monkeypatch.setattr(google_reviews, "exchange_code", _exchange)
    monkeypatch.setattr(google_reviews, "list_accounts", _accounts)

    nonce, browser_hash = new_binding()
    state = channels_router._google_oauth_state(owner.id, None, browser_hash)
    client.cookies.set("oauth_bind_google", nonce)

    res = client.get(
        f"/api/v1/channels/google/callback?code=c&state={state}",
        follow_redirects=False,
    )

    assert "google_error=permission_denied" in res.headers["location"]


@pytest.mark.asyncio
async def test_no_accessible_locations_is_an_error_not_a_zero_success(
    client, db, monkeypatch
):
    """0 added used to render as 'connected! 0 locations added'."""
    from app.modules.channels import google_reviews, router as channels_router
    from app.modules.channels.google_reviews import GoogleReviewsError
    from app.modules.channels.oauth_binding import new_binding

    owner, _employee = await _seed_team(db)

    async def _exchange(code, redirect_uri):
        return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

    async def _accounts(token):
        return [{"name": "accounts/acc-1", "accountName": "Acme"}]

    async def _locations(self, account_id):
        raise GoogleReviewsError("no access to locations", 403)

    async def _close(self):
        return None

    monkeypatch.setattr(google_reviews, "exchange_code", _exchange)
    monkeypatch.setattr(google_reviews, "list_accounts", _accounts)
    monkeypatch.setattr(google_reviews.GoogleReviewsClient, "list_locations", _locations)
    monkeypatch.setattr(google_reviews.GoogleReviewsClient, "close", _close)

    nonce, browser_hash = new_binding()
    state = channels_router._google_oauth_state(owner.id, None, browser_hash)
    client.cookies.set("oauth_bind_google", nonce)

    res = client.get(
        f"/api/v1/channels/google/callback?code=c&state={state}",
        follow_redirects=False,
    )

    assert "google_error=no_locations_access" in res.headers["location"]


@pytest.mark.asyncio
async def test_a_state_planted_in_another_browser_is_rejected(
    client, db, monkeypatch
):
    """The callback must come from the browser that started the flow."""
    from app.modules.channels import google_reviews, router as channels_router
    from app.modules.channels.oauth_binding import new_binding

    owner, _employee = await _seed_team(db)

    async def _exchange(code, redirect_uri):
        return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

    monkeypatch.setattr(google_reviews, "exchange_code", _exchange)

    _nonce, browser_hash = new_binding()
    state = channels_router._google_oauth_state(owner.id, None, browser_hash)
    # A different browser (no matching cookie) presents the planted state.
    client.cookies.set("oauth_bind_google", "someone-elses-browser")

    res = client.get(
        f"/api/v1/channels/google/callback?code=c&state={state}",
        follow_redirects=False,
    )

    assert res.status_code in (302, 307)
    assert "google_error=invalid_state" in res.headers["location"]
    assert (
        await db.execute(select(Channel).where(Channel.platform == "google_reviews"))
    ).scalar_one_or_none() is None
