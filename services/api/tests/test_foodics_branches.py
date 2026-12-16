"""F4 - Foodics branches with the tenant's Sayvors mapping."""
import pytest

from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token
from app.modules.integrations.foodics import client as foodics_client
from app.modules.integrations.foodics import service
from app.modules.integrations.foodics.models import PosBranchLink, PosConnection

pytestmark = pytest.mark.asyncio

TENANT = "tenant-branches"

PAGE = {
    "data": [
        {"id": "br-1", "name": "Jubail Branch", "reference": "B01", "phone": "011"},
        {"id": "br-2", "name": "Dammam Branch"},
    ],
    "meta": {"current_page": 1, "last_page": 1},
}


async def _connection(db, tenant: str = TENANT):
    conn = PosConnection(
        tenant_id=tenant, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    )
    db.add(conn)
    await db.commit()
    return conn


async def _channel(db, channel_id="ch-1", tenant=TENANT, platform="google_reviews"):
    ch = Channel(
        id=channel_id, user_id=tenant, platform=platform, platform_user_id="acc",
        listing_key=channel_id, status="active", display_name="Jubail",
    )
    db.add(ch)
    await db.commit()
    return ch


async def test_branches_are_listed_with_their_mapping(db, monkeypatch):
    await _connection(db)
    await _channel(db)

    async def _branches(self, **params):
        return PAGE

    monkeypatch.setattr(foodics_client.FoodicsClient, "branches", _branches)
    await service.save_branch_mapping(
        db, TENANT, foodics_branch_id="br-1", branch_name="Jubail Branch",
        channel_id="ch-1",
    )

    _conn, rows = await service.list_branches(db, TENANT)

    assert [r["id"] for r in rows] == ["br-1", "br-2"]
    assert rows[0]["channel_id"] == "ch-1"
    assert rows[1]["channel_id"] is None


async def test_a_revoked_token_flips_the_connection_to_reauth(db, monkeypatch):
    connection = await _connection(db)

    async def _revoked(self, **params):
        raise foodics_client.FoodicsAuthError(401, "revoked")

    monkeypatch.setattr(foodics_client.FoodicsClient, "branches", _revoked)

    with pytest.raises(service.FoodicsConnectError, match="reconnect"):
        await service.list_branches(db, TENANT)

    await db.refresh(connection)
    assert connection.status == "needs_reauth"


async def test_mapping_requires_an_owned_google_location(db):
    await _connection(db)
    await _channel(db, "ch-mine")
    await _channel(db, "ch-foreign", tenant="other-tenant")
    await _channel(db, "ch-ig", platform="instagram")

    with pytest.raises(ValueError):
        await service.save_branch_mapping(
            db, TENANT, foodics_branch_id="br-1", branch_name="B", channel_id="ch-foreign",
        )
    with pytest.raises(ValueError):
        await service.save_branch_mapping(
            db, TENANT, foodics_branch_id="br-1", branch_name="B", channel_id="ch-ig",
        )
    link = await service.save_branch_mapping(
        db, TENANT, foodics_branch_id="br-1", branch_name="B", channel_id="ch-mine",
    )
    assert link.channel_id == "ch-mine"

    # Unmapping keeps the row (audit) with a null channel.
    link = await service.save_branch_mapping(
        db, TENANT, foodics_branch_id="br-1", branch_name="B", channel_id=None,
    )
    assert link.channel_id is None
    assert (await db.execute(PosBranchLink.__table__.select())).first() is not None


async def test_mapping_without_a_connection_is_refused(db):
    with pytest.raises(service.FoodicsConnectError):
        await service.save_branch_mapping(
            db, TENANT, foodics_branch_id="br-1", branch_name="B", channel_id=None,
        )


async def test_the_branches_endpoint_roundtrip(client, db, user_id, monkeypatch):
    db.add(PosConnection(
        tenant_id=user_id, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    ))
    db.add(Channel(
        id="ch-own", user_id=user_id, platform="google_reviews",
        platform_user_id="acc", listing_key="ch-own", status="active",
        display_name="Jubail",
    ))
    await db.commit()

    async def _branches(self, **params):
        return PAGE

    monkeypatch.setattr(foodics_client.FoodicsClient, "branches", _branches)

    got = client.get("/api/v1/integrations/foodics/branches")
    assert got.status_code == 200, got.text
    assert got.json()["connected"] is True
    assert len(got.json()["branches"]) == 2

    put = client.put(
        "/api/v1/integrations/foodics/branches/br-1",
        json={"channel_id": "ch-own", "branch_name": "Jubail Branch"},
    )
    assert put.status_code == 200, put.text
    assert put.json()["channel_id"] == "ch-own"

    after = client.get("/api/v1/integrations/foodics/branches").json()
    assert after["branches"][0]["channel_id"] == "ch-own"

    foreign = client.put(
        "/api/v1/integrations/foodics/branches/br-2",
        json={"channel_id": "ch-not-mine"},
    )
    assert foreign.status_code == 404
