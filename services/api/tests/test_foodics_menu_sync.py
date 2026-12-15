"""The Foodics menu mirror: bounded, idempotent, never empties on a partial pass."""
import pytest
from sqlalchemy import select

from app.modules.catalog.models import CatalogItem
from app.modules.channels.service import encrypt_token
from app.modules.integrations.foodics import ratelimit, sync_worker
from app.modules.integrations.foodics.client import FoodicsAuthError
from app.modules.integrations.foodics.models import PosConnection

pytestmark = pytest.mark.asyncio

PRODUCTS = [
    {
        "id": "p1", "name": "Burger", "price": 10, "sku": "P1",
        "is_active": True, "is_ready": True, "updated_at": "t1",
    },
    {"id": "p2", "name": "Cola", "price": 3, "is_active": True, "is_ready": False},
]


class _Client:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = 0

    async def products(self, **params):
        self.calls += 1
        if not self.pages:
            return _page([])
        return self.pages.pop(0)


def _page(items, current=1, last=1):
    return {"data": items, "meta": {"current_page": current, "last_page": last}}


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    async def _allow(connection_id, **kwargs):
        return True

    monkeypatch.setattr(ratelimit, "acquire", _allow)


async def _connection(db):
    conn = PosConnection(
        tenant_id="tenant-menu", provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    )
    db.add(conn)
    await db.commit()
    return conn


async def _item(db, name):
    return (
        await db.execute(select(CatalogItem).where(CatalogItem.name == name))
    ).scalar_one()


async def test_products_become_catalog_items(db):
    connection = await _connection(db)

    totals = await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))

    assert totals["created"] == 2
    burger = await _item(db, "Burger")
    assert float(burger.price) == 10
    assert burger.in_stock is True
    cola = await _item(db, "Cola")
    # is_ready false => not in stock, but still visible
    assert cola.in_stock is False
    assert cola.active is True


async def test_a_second_pass_with_the_same_payload_writes_nothing(db):
    connection = await _connection(db)
    await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))

    totals = await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))

    assert totals["skipped"] == 2
    assert totals["created"] == 0 and totals["updated"] == 0


async def test_a_changed_price_updates_the_item(db):
    connection = await _connection(db)
    await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))

    changed = [{**PRODUCTS[0], "price": 12}, PRODUCTS[1]]
    totals = await sync_worker.sync_menu(db, connection, client=_Client([_page(changed)]))

    assert totals["updated"] == 1
    assert float((await _item(db, "Burger")).price) == 12


async def test_a_removed_product_is_retired_only_on_a_complete_pass(db):
    connection = await _connection(db)
    await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))

    await sync_worker.sync_menu(db, connection, client=_Client([_page([PRODUCTS[0]])]))

    cola = await _item(db, "Cola")
    assert cola.active is False
    assert cola.in_stock is False


async def test_a_rate_limited_pass_never_retires_anything(db, monkeypatch):
    connection = await _connection(db)
    await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))

    async def _deny(connection_id, **kwargs):
        return False

    monkeypatch.setattr(ratelimit, "acquire", _deny)
    totals = await sync_worker.sync_menu(db, connection, client=_Client([_page([PRODUCTS[0]])]))

    assert totals["deactivated"] == 0
    assert (await _item(db, "Cola")).active is True


async def test_products_and_menu_read_the_mirror(client, db, user_id):
    """The hub's Products/Menu tabs read our mirror, never Foodics."""
    from app.modules.catalog.models import CatalogItem
    from app.modules.integrations.foodics.models import PosConnection, PosProductLink

    db.add(PosConnection(
        id="conn-hub", tenant_id=user_id, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    ))
    db.add_all([
        CatalogItem(id="cat-b", tenant_id=user_id, name="Burger", price=10, currency="SAR", in_stock=True),
        CatalogItem(id="cat-c", tenant_id=user_id, name="Cola", price=3, in_stock=False),
        PosProductLink(
            id="lnk-b", connection_id="conn-hub", foodics_product_id="fp1",
            catalog_item_id="cat-b", foodics_category="Mains",
        ),
        PosProductLink(
            id="lnk-c", connection_id="conn-hub", foodics_product_id="fp2",
            catalog_item_id="cat-c", foodics_category="Drinks",
        ),
    ])
    await db.commit()

    products = client.get("/api/v1/integrations/foodics/products").json()["items"]
    assert {p["name"] for p in products} == {"Burger", "Cola"}
    cola = next(p for p in products if p["name"] == "Cola")
    assert cola["in_stock"] is False and cola["category"] == "Drinks"

    filtered = client.get("/api/v1/integrations/foodics/products?search=bur").json()["items"]
    assert [p["name"] for p in filtered] == ["Burger"]

    groups = client.get("/api/v1/integrations/foodics/menu").json()["groups"]
    assert [g["category"] for g in groups] == ["Drinks", "Mains"]


async def test_a_revoked_token_parks_the_connection(db):
    connection = await _connection(db)

    class _Revoked:
        async def products(self, **params):
            raise FoodicsAuthError(401, "revoked")

    result = await sync_worker.sync_connection(db, connection, client=_Revoked())

    assert result == {"error": "needs_reauth"}
    await db.refresh(connection)
    assert connection.status == "needs_reauth"


async def test_disconnect_retires_the_mirrored_items_only(db, monkeypatch):
    """A disconnected POS must stop being quoted - manual items stay."""
    import uuid

    from app.modules.integrations.foodics import service

    connection = await _connection(db)
    await sync_worker.sync_menu(db, connection, client=_Client([_page(PRODUCTS)]))
    manual = CatalogItem(
        id=str(uuid.uuid4()), tenant_id=connection.tenant_id,
        name="Manual item", active=True,
    )
    db.add(manual)
    await db.commit()

    async def _revoke(token):
        return True

    monkeypatch.setattr(
        "app.modules.integrations.foodics.oauth.revoke_token", _revoke
    )

    assert await service.disconnect(db, connection.tenant_id, connection.id) is True

    burger = await _item(db, "Burger")
    assert burger.active is False
    assert burger.in_stock is False
    assert burger.availability_note == "Foodics disconnected"
    # The tenant's own catalog is untouched.
    assert (await _item(db, "Manual item")).active is True
