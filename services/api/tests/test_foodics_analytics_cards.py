"""Foodics analytics cards: cache-only aggregates, gated by connection."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.modules.catalog.models import CatalogItem
from app.modules.channels.service import encrypt_token
from app.modules.integrations.foodics import analytics as analytics_service
from app.modules.integrations.foodics.models import PosConnection, PosCustomer, PosOrder

pytestmark = pytest.mark.asyncio

TENANT = "tenant-analytics"


def _order(order_id, day, total, items, opened, closed=None, connection="conn-1"):
    return PosOrder(
        id=f"po-{order_id}",
        connection_id=connection,
        foodics_order_id=order_id,
        reference=order_id,
        business_date=day.isoformat(),
        total_price=total,
        items=items,
        opened_at=opened,
        closed_at=closed,
    )


async def _connection(db, tenant=TENANT, connection_id="conn-1"):
    conn = PosConnection(
        id=connection_id, tenant_id=tenant, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    )
    db.add(conn)
    await db.commit()
    return conn


async def test_no_connection_means_no_cards(db):
    assert await analytics_service.analytics(db, "nobody") == {"connected": False}


async def test_the_aggregates_come_from_the_cache(db):
    await _connection(db)
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    db.add_all([
        # Today: one open order, one closed.
        _order("o1", today, 30.5,
               [{"name": "Burger", "quantity": 2, "total_price": 20},
                {"name": "Cola", "quantity": 1, "total_price": 5}],
               f"{today.isoformat()} 19:05:00", closed=None),
        _order("o2", today, 12,
               [{"name": "Burger", "quantity": 1, "total_price": 10}],
               f"{today.isoformat()} 19:40:00", closed=f"{today.isoformat()} 20:00:00"),
        # Yesterday.
        _order("o3", yesterday, 7,
               [{"name": "Cola", "quantity": 1, "total_price": 7}],
               f"{yesterday.isoformat()} 12:10:00", closed=f"{yesterday.isoformat()} 12:30:00"),
        PosCustomer(
            id="pc-1", connection_id="conn-1", foodics_customer_id="c1",
            name="Alex", order_count=3,
        ),
        CatalogItem(
            id="cat-1", tenant_id=TENANT, name="Sold out item", in_stock=False,
        ),
    ])
    await db.commit()

    out = await analytics_service.analytics(db, TENANT, days=7)

    assert out["connected"] is True
    overview = out["overview"]
    assert overview["orders_today"] == 2
    assert overview["revenue_today"] == 42.5
    assert overview["orders_yesterday"] == 1
    assert overview["revenue_yesterday"] == 7.0
    assert overview["live_queue"] == 1  # only o1 has no closed_at
    assert overview["new_customers_week"] == 1
    assert overview["menu_unavailable"] == 1

    # One point per day, empty days included.
    assert len(out["series"]) == 7
    today_point = next(p for p in out["series"] if p["date"] == today.isoformat())
    assert today_point == {"date": today.isoformat(), "orders": 2, "revenue": 42.5}

    # Top items aggregated across orders, by quantity.
    assert out["top_items"][0] == {"name": "Burger", "quantity": 3, "revenue": 30.0}
    assert {"name": "Cola", "quantity": 2, "revenue": 12.0} in out["top_items"]

    # Peak hours from the order timestamps.
    assert len(out["peak_hours"]) == 24
    assert out["peak_hours"][19] == 2
    assert out["peak_hours"][12] == 1


async def test_another_tenants_orders_never_count(db):
    await _connection(db)
    await _connection(db, tenant="other-tenant", connection_id="conn-2")
    today = datetime.now(timezone.utc).date()
    db.add_all([
        _order("mine", today, 5, [], f"{today.isoformat()} 10:00:00"),
        _order("theirs", today, 900, [], f"{today.isoformat()} 10:00:00", connection="conn-2"),
    ])
    await db.commit()

    out = await analytics_service.analytics(db, TENANT, days=7)

    assert out["overview"]["revenue_today"] == 5.0


async def test_the_endpoint_is_tenant_scoped(client, db, user_id):
    from app.modules.channels.models import Channel

    db.add(Channel(
        id="foodics-ch", user_id=user_id, platform="google_reviews",
        platform_user_id="acc", listing_key="foodics-ch", status="active",
    ))
    db.add(PosConnection(
        id="conn-own", tenant_id=user_id, provider="foodics",
        access_token=encrypt_token("tok"), status="active",
    ))
    await db.commit()

    res = client.get("/api/v1/integrations/foodics/analytics?days=7")

    assert res.status_code == 200, res.text
    assert res.json()["connected"] is True


async def test_non_active_connection_is_not_connected(db):
    db.add(PosConnection(
        id="conn-needs-reauth", tenant_id="tenant-inactive", provider="foodics",
        access_token=encrypt_token("dummy"), status="needs_reauth",
    ))
    await db.commit()

    assert await analytics_service.analytics(db, "tenant-inactive") == {
        "connected": False
    }
