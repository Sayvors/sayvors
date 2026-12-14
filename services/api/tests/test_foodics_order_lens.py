"""Order Lens: the order cache, the prompt block and its isolation."""
import pytest

from app.modules.channels.service import encrypt_token, hash_contact_phone
from app.modules.integrations.foodics import context
from app.modules.integrations.foodics.models import PosConnection, PosOrder

pytestmark = pytest.mark.asyncio

TENANT = "tenant-orders"
ORDER = {
    "timestamp": 1603798700,
    "event": "order.delivery.updated",
    "business": {"name": "Happy Meal", "reference": 154543},
    "order": {
        "id": "o-1",
        "reference": "00292",
        "number": 1,
        "status": 4,
        "delivery_status": "delivered",
        "total_price": 24.15,
        "business_date": "2019-11-28",
        "opened_at": "2019-11-28 06:05:00",
        "updated_at": "2019-11-28 10:23:21",
        "branch": {"id": "b1", "name": "Branch 01"},
        "customer": {"id": "c1", "dial_code": 966, "phone": "542325489"},
        "products": [
            {"product": {"id": "pr1", "name": "Tuna Sandwich"}, "quantity": 2, "total_price": 20},
        ],
    },
}


async def _connection(db, tenant: str = TENANT):
    conn = PosConnection(
        tenant_id=tenant, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    )
    db.add(conn)
    await db.commit()
    return conn


async def _cached_order(db, connection, phone="966542325489", order_id="o-1"):
    from app.modules.integrations.foodics.events_worker import normalize

    summary = normalize({**ORDER, "order": {**ORDER["order"], "id": order_id}})
    await context._upsert_order(db, connection, summary)
    await db.commit()


async def test_the_contact_gets_their_orders_rendered(db):
    connection = await _connection(db)
    await _cached_order(db, connection)

    block = await context.orders_block(db, tenant_id=TENANT, contact="966542325489")

    assert "RECENT FOODICS ORDERS" in block
    assert "00292" in block
    assert "Branch 01" in block
    assert "2x Tuna Sandwich" in block
    # The block is data: it never shows the customer's raw phone.
    assert "542325489" not in block


async def test_another_contact_or_tenant_gets_nothing(db):
    connection = await _connection(db)
    await _cached_order(db, connection)

    assert await context.orders_block(db, tenant_id=TENANT, contact="966500000000") == ""
    other = await _connection(db, tenant="other-tenant")
    await _cached_order(db, other)
    assert await context.orders_block(db, tenant_id="other-tenant", contact="966542325489") != ""
    # Same contact, but this tenant has no order for them.
    assert await context.orders_block(db, tenant_id="tenant-empty", contact="966542325489") == ""


async def test_a_sparse_update_never_erases_known_fields(db):
    connection = await _connection(db)
    await _cached_order(db, connection)

    from app.modules.integrations.foodics.events_worker import normalize

    sparse = normalize({
        "event": "order.updated",
        "business": {"reference": 154543},
        "order": {"id": "o-1", "status": 5, "updated_at": "2020-01-01 10:00:00"},
    })
    await context._upsert_order(db, connection, sparse)
    await db.commit()

    row = (await db.execute(PosOrder.__table__.select())).first()
    assert row.status == "5"
    assert row.reference == "00292"  # kept
    assert row.total_price == 24.15  # kept


async def test_replaying_the_same_order_writes_once(db):
    connection = await _connection(db)
    await _cached_order(db, connection)

    from app.modules.integrations.foodics.events_worker import normalize

    changed = await context._upsert_order(db, connection, normalize(ORDER))

    assert changed is False
    assert len((await db.execute(PosOrder.__table__.select())).all()) == 1


async def test_no_connection_means_no_block(db):
    assert await context.orders_block(db, tenant_id=TENANT, contact="966542325489") == ""


async def test_a_non_phone_contact_is_ignored(db):
    connection = await _connection(db)
    await _cached_order(db, connection)

    assert await context.orders_block(db, tenant_id=TENANT, contact="ig-12345") == ""


async def test_the_shared_reply_context_includes_orders_only_with_a_contact(db):
    from app.modules.assistant.reply_context import ORDERS, build_reply_context

    connection = await _connection(db)
    await _cached_order(db, connection)
    hash_contact_phone("966542325489")  # the same key the block matches on

    with_contact = await build_reply_context(
        db, tenant_id=TENANT, surface="whatsapp",
        include=(ORDERS,), contact="966542325489",
    )
    assert ORDERS in with_contact.sizes

    without = await build_reply_context(
        db, tenant_id=TENANT, surface="whatsapp", include=(ORDERS,),
    )
    assert ORDERS not in without.sizes
