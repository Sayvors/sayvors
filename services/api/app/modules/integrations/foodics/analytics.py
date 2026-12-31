"""Foodics analytics: aggregates over the local POS cache.

Read-only over ``pos_orders`` / ``pos_customers`` / catalog / branch links -
never a live Foodics call on page load, so the dashboard stays fast at any
tenant size and works while Foodics is briefly down.

Portability rules that shape this file:
- days are Foodics' own ``business_date`` strings (ISO dates), which compare
  and group correctly as text on both SQLite and Postgres;
- per-order work (items, hours) is done in Python over a bounded window of
  rows, because the order ``items`` column is JSON no portable SQL aggregates.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from ...catalog.models import CatalogItem
from .models import PosConnection, PosCustomer, PosOrder

logger = logging.getLogger(__name__)

# One page's worth of orders is enough for item/hour charts; larger tenants
# get the newest window rather than a table scan.
MAX_ANALYSED_ORDERS = 5000
PEAK_HOURS = 24


def _money(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


async def _connection(db, tenant_id: str) -> PosConnection | None:
    """The tenant's live Foodics connection.

    Only an ``active`` connection counts: a ``needs_reauth`` or revoked row
    (or a stale demo token) must not surface Foodics analytics as connected.
    Other Foodics readers (review requests, order context) use the same filter.
    """
    return (
        await db.execute(
            select(PosConnection).where(
                PosConnection.tenant_id == tenant_id,
                PosConnection.provider == "foodics",
                PosConnection.status == "active",
            )
        )
    ).scalar_one_or_none()


async def analytics(
    db, tenant_id: str, *, days: int = 30, month: date | None = None
) -> dict:
    """Everything the Foodics cards need, or ``{"connected": False}``.

    ``month`` scopes the window to one calendar month (the monthly report);
    otherwise the last ``days`` days ending today.
    """
    connection = await _connection(db, tenant_id)
    if connection is None:
        return {"connected": False}

    if month is not None:
        first = month.replace(day=1)
        end_date = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        start = first
        days = (end_date - start).days + 1
        today = end_date
    else:
        days = max(1, min(int(days), 365))
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=days - 1)
    start_s = start.isoformat()
    end_s = today.isoformat()
    today_s = end_s
    yesterday_s = (today - timedelta(days=1)).isoformat()

    # ── Overview ─────────────────────────────────────────────────────
    by_day = {
        day: (count, revenue)
        for day, count, revenue in (
            await db.execute(
                select(
                    PosOrder.business_date,
                    func.count(PosOrder.id),
                    func.coalesce(func.sum(PosOrder.total_price), 0),
                )
                .where(
                    PosOrder.connection_id == connection.id,
                    PosOrder.business_date.isnot(None),
                    PosOrder.business_date >= start_s,
                    PosOrder.business_date <= end_s,
                )
                .group_by(PosOrder.business_date)
            )
        ).all()
    }

    live_queue = (
        await db.execute(
            select(func.count(PosOrder.id)).where(
                PosOrder.connection_id == connection.id,
                PosOrder.closed_at.is_(None),
            )
        )
    ).scalar_one()
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    new_customers = (
        await db.execute(
            select(func.count(PosCustomer.id)).where(
                PosCustomer.connection_id == connection.id,
                PosCustomer.created_at >= week_ago,
            )
        )
    ).scalar_one()
    menu_unavailable = (
        await db.execute(
            select(func.count(CatalogItem.id)).where(
                CatalogItem.tenant_id == tenant_id,
                CatalogItem.in_stock.is_(False),
            )
        )
    ).scalar_one()

    today_count, today_revenue = by_day.get(today_s, (0, 0))
    yday_count, yday_revenue = by_day.get(yesterday_s, (0, 0))

    # ── Series + items + hours (bounded, in Python) ───────────────────
    rows = (
        await db.execute(
            select(PosOrder)
            .where(
                PosOrder.connection_id == connection.id,
                PosOrder.business_date.isnot(None),
                PosOrder.business_date >= start_s,
                PosOrder.business_date <= end_s,
            )
            .order_by(PosOrder.business_date.desc())
            .limit(MAX_ANALYSED_ORDERS)
        )
    ).scalars().all()

    series: list[dict] = []
    for offset in range(days):
        day = (start + timedelta(days=offset)).isoformat()
        count, revenue = by_day.get(day, (0, 0))
        series.append({"date": day, "orders": int(count or 0), "revenue": _money(revenue)})

    item_qty: Counter[str] = Counter()
    item_revenue: dict[str, float] = {}
    hours = [0] * PEAK_HOURS
    for order in rows:
        for item in order.items or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:80]
            if not name:
                continue
            qty = int(item.get("quantity") or 1)
            item_qty[name] += qty
            item_revenue[name] = item_revenue.get(name, 0.0) + _money(item.get("total_price"))
        stamp = str(order.opened_at or "")
        if len(stamp) >= 13 and stamp[11:13].isdigit():
            hour = int(stamp[11:13])
            if 0 <= hour < PEAK_HOURS:
                hours[hour] += 1

    top_items = [
        {"name": name, "quantity": qty, "revenue": _money(item_revenue.get(name))}
        for name, qty in item_qty.most_common(10)
    ]

    return {
        "connected": True,
        "status": connection.status,
        "days": days,
        "overview": {
            "orders_today": int(today_count or 0),
            "revenue_today": _money(today_revenue),
            "orders_yesterday": int(yday_count or 0),
            "revenue_yesterday": _money(yday_revenue),
            "live_queue": int(live_queue or 0),
            "new_customers_week": int(new_customers or 0),
            "menu_unavailable": int(menu_unavailable or 0),
        },
        "series": series,
        "top_items": top_items,
        "peak_hours": hours,
    }
