"""Guest Graph: the customer cache, its block and its isolation."""
import pytest

from app.modules.channels.service import encrypt_token
from app.modules.integrations.foodics import context
from app.modules.integrations.foodics.events_worker import normalize
from app.modules.integrations.foodics.models import PosConnection, PosCustomer

pytestmark = pytest.mark.asyncio

TENANT = "tenant-guests"
CUSTOMER = {
    "timestamp": 1610497917,
    "event": "customer.created",
    "business": {"name": "Happy Meal", "reference": 154543},
    "customer": {
        "id": "c-1",
        "name": "Alex Mart",
        "dial_code": 966,
        "phone": "512596548",
        "order_count": 12,
        "last_order_at": "2026-12-01 18:00:00",
        "is_loyalty_enabled": True,
        "updated_at": "2026-12-02 10:00:00",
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


async def _cache(db, connection, payload=CUSTOMER):
    await context._upsert_customer(db, connection, normalize(payload))
    await db.commit()


async def test_a_returning_customer_is_recognised(db):
    connection = await _connection(db)
    await _cache(db, connection)

    block = await context.customer_block(db, tenant_id=TENANT, contact="966512596548")

    assert "Alex Mart" in block
    assert "12 order" in block
    assert "loyalty member" in block
    # Data only: the raw phone never appears.
    assert "512596548" not in block


async def test_a_stranger_gets_no_block(db):
    connection = await _connection(db)
    await _cache(db, connection)

    assert await context.customer_block(db, tenant_id=TENANT, contact="966500000000") == ""
    # And another tenant never sees this customer.
    assert await context.customer_block(db, tenant_id="other", contact="966512596548") == ""


async def test_a_sparse_update_keeps_the_name_and_loyalty(db):
    connection = await _connection(db)
    await _cache(db, connection)

    sparse = normalize({
        "event": "customer.updated",
        "business": {"reference": 154543},
        "customer": {"id": "c-1", "phone": "512596548", "dial_code": 966},
    })
    await context._upsert_customer(db, connection, sparse)
    await db.commit()

    row = (await db.execute(PosCustomer.__table__.select())).first()
    assert row.name == "Alex Mart"
    assert row.loyalty_enabled is True
    assert row.order_count == 12


async def test_a_replay_writes_once(db):
    connection = await _connection(db)
    await _cache(db, connection)

    changed = await context._upsert_customer(db, connection, normalize(CUSTOMER))

    assert changed is False
    assert len((await db.execute(PosCustomer.__table__.select())).all()) == 1


async def test_the_reply_context_carries_the_guest_block(db):
    from app.modules.assistant.reply_context import GUEST, build_reply_context

    connection = await _connection(db)
    await _cache(db, connection)

    ctx = await build_reply_context(
        db, tenant_id=TENANT, surface="whatsapp", include=(GUEST,),
        contact="966512596548",
    )

    assert GUEST in ctx.sizes
    assert "Alex Mart" in ctx.render()
