"""The Foodics event worker: routing, normalization and idempotency."""
import pytest

from app.modules.integrations.foodics import events_worker
from app.modules.integrations.foodics.models import (
    FoodicsWebhookEvent,
    PosConnection,
)

pytestmark = pytest.mark.asyncio

ORDER = {
    "timestamp": 1603798700,
    "event": "order.created",
    "business": {"name": "Happy Meal", "reference": 154543},
    "order": {
        "id": "8f3d59aa",
        "reference": "00292",
        "number": 1,
        "status": 4,
        "total_price": 24.15,
        "business_date": "2019-11-28",
        "opened_at": "2019-11-28 06:05:00",
        "updated_at": "2019-11-28 10:23:21",
        "branch": {"id": "8d82ff0c", "name": "Branch 01"},
        "customer": {"id": "8d831d65", "dial_code": 966, "phone": "542325489"},
        "products": [
            {"product": {"id": "8d90b8d1", "name": "Tuna Sandwich"}, "quantity": 2, "total_price": 20}
        ],
    },
}

CUSTOMER = {
    "timestamp": 1610497917,
    "event": "customer.created",
    "business": {"name": "Happy Meal", "reference": 154543},
    "customer": {
        "id": "92b7af76",
        "name": "Alex Mart",
        "dial_code": 966,
        "phone": "512596548",
        "order_count": 3,
        "is_loyalty_enabled": True,
    },
}

MENU = {
    "timestamp": 1613176385,
    "event": "menu.updated",
    "business": {"name": "Happy Meal", "reference": 154543},
    "entity": {"type": "product", "id": "906921e5"},
}


def test_an_order_normalizes_without_raw_pii():
    out = events_worker.normalize(ORDER)

    assert out["kind"] == "order"
    assert out["order_id"] == "8f3d59aa"
    assert out["branch_name"] == "Branch 01"
    assert out["total_price"] == 24.15
    assert out["items"][0]["name"] == "Tuna Sandwich"
    # The phone is hashed (matchable) + encrypted (recoverable), never raw.
    assert out["customer_phone_hash"]
    assert "542325489" not in str(out["customer_phone_hash"])
    assert out["customer_phone"] and out["customer_phone"] != "966542325489"


def test_a_customer_and_a_menu_event_normalize():
    customer = events_worker.normalize(CUSTOMER)
    assert customer["kind"] == "customer"
    assert customer["customer_id"] == "92b7af76"
    assert customer["phone_hash"]

    menu = events_worker.normalize(MENU)
    assert menu["kind"] == "menu"
    assert menu["entity_type"] == "product"
    assert menu["entity_id"] == "906921e5"


async def _seed(db, *, business_id="154543"):
    connection = PosConnection(
        tenant_id="tenant-1", provider="foodics", business_id=business_id,
        access_token="enc", status="active",
    )
    event = FoodicsWebhookEvent(
        dedupe_key="order.created:154543:order:8f3d59aa:2019-11-28 10:23:21",
        event_type="order.created",
        business_ref="154543",
        payload=ORDER,
    )
    db.add_all([connection, event])
    await db.commit()
    return connection, event


async def test_an_event_is_routed_to_its_tenant_once(db):
    connection, event = await _seed(db)

    await events_worker.process_event(db, event.dedupe_key)

    await db.refresh(event)
    await db.refresh(connection)
    assert event.processed_at is not None
    assert event.connection_id == connection.id
    assert event.normalized["order_id"] == "8f3d59aa"
    assert connection.last_sync_at is not None

    # A redelivery of the same event is a no-op.
    first_processed = event.processed_at
    await events_worker.process_event(db, event.dedupe_key)
    await db.refresh(event)
    assert event.processed_at == first_processed


async def test_an_unknown_business_is_kept_but_never_applied(db):
    _connection, event = await _seed(db, business_id="someone-else")

    await events_worker.process_event(db, event.dedupe_key)

    await db.refresh(event)
    assert event.processed_at is not None
    assert event.connection_id is None
    assert event.normalized["business_ref"] == "154543"
