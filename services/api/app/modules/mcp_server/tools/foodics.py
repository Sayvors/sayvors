"""MCP read tools: Foodics POS summary, menu, branches, orders and context."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from ..auth import current_tenant
from ..tooling import register_read_tool
from .common import (
    as_of_line,
    clamp_days,
    clamp_int,
    location_label,
    no_location_message,
    now_utc,
    resolve_channel,
    resolve_google_channel,
    session,
    short,
    table,
    when,
)


async def _foodics_connection(db, tenant: str):
    from ...integrations.foodics.models import PosConnection

    return (
        await db.execute(
            select(PosConnection).where(
                PosConnection.tenant_id == tenant,
                PosConnection.provider == "foodics",
            )
        )
    ).scalar_one_or_none()


async def _branch_ids_for_location(db, connection, location_id: str, tenant: str):
    from ...integrations.foodics.models import PosBranchLink

    channel = await resolve_google_channel(db, tenant, location_id)
    if channel is None:
        return None, None
    links = list(
        (
            await db.execute(
                select(PosBranchLink).where(
                    PosBranchLink.connection_id == connection.id,
                    PosBranchLink.channel_id == channel.id,
                )
            )
        ).scalars().all()
    )
    return channel, {link.foodics_branch_id for link in links}


def _order_items_text(order, *, max_items: int = 8) -> str:
    parts = []
    for item in (order.items or [])[:max_items]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        qty = item.get("quantity") or 1
        parts.append(f"{qty}x {name}")
    return "; ".join(parts) if parts else "-"


@register_read_tool
async def sayvors_foodics_summary(
    days: int = 7, location_id: str | None = None
) -> str:
    """Foodics POS summary from the local order cache: today, window, top items.

    Args:
        days: lookback window in days (1-90).
        location_id: optional Google location id; requires a Foodics branch
            mapping for branch-scoped numbers.

    Returns:
        Markdown: today/yesterday orders and revenue, live queue, window
        totals, new customers, unavailable menu items, top items, peak hours.
    """
    from ...catalog.models import CatalogItem
    from ...integrations.foodics.models import PosCustomer, PosOrder

    tenant = current_tenant()
    days = clamp_int(days, 7, 1, 90)
    today = now_utc().date()
    start = (today - timedelta(days=days - 1)).isoformat()
    end = today.isoformat()
    yesterday = (today - timedelta(days=1)).isoformat()
    async with session() as db:
        connection = await _foodics_connection(db, tenant)
        if connection is None:
            return "\n".join(
                ["# Foodics summary", as_of_line(), "", "Foodics is not connected in this workspace."]
            )
        branch_ids = None
        branch_note = "workspace-wide"
        if location_id:
            channel, branch_ids = await _branch_ids_for_location(
                db, connection, location_id, tenant
            )
            if channel is None:
                return no_location_message(location_id)
            if not branch_ids:
                return (
                    f"Location '{location_label(channel)}' has no Foodics branch mapping. "
                    "Map it in Sayvors → Foodics branches first."
                )
            branch_note = f"branch-mapped to {location_label(channel)}"

        def _scope(stmt):
            stmt = stmt.where(PosOrder.connection_id == connection.id)
            if branch_ids is not None:
                stmt = stmt.where(PosOrder.branch_id.in_(branch_ids))
            return stmt

        by_day = {
            day: (int(count or 0), float(revenue or 0))
            for day, count, revenue in (
                await db.execute(
                    _scope(
                        select(
                            PosOrder.business_date,
                            func.count(PosOrder.id),
                            func.coalesce(func.sum(PosOrder.total_price), 0),
                        )
                    )
                    .where(
                        PosOrder.business_date.isnot(None),
                        PosOrder.business_date >= start,
                        PosOrder.business_date <= end,
                    )
                    .group_by(PosOrder.business_date)
                )
            ).all()
        }
        live_queue = int(
            (
                await db.execute(
                    _scope(select(func.count(PosOrder.id))).where(
                        PosOrder.closed_at.is_(None)
                    )
                )
            ).scalar_one()
            or 0
        )
        window_orders, window_revenue = (
            await db.execute(
                _scope(
                    select(
                        func.count(PosOrder.id),
                        func.coalesce(func.sum(PosOrder.total_price), 0),
                    )
                ).where(
                    PosOrder.business_date.isnot(None),
                    PosOrder.business_date >= start,
                    PosOrder.business_date <= end,
                )
            )
        ).one()
        week_ago = now_utc() - timedelta(days=7)
        new_customers = int(
            (
                await db.execute(
                    select(func.count(PosCustomer.id)).where(
                        PosCustomer.connection_id == connection.id,
                        PosCustomer.created_at >= week_ago,
                    )
                )
            ).scalar_one()
            or 0
        )
        unavailable = int(
            (
                await db.execute(
                    select(func.count(CatalogItem.id)).where(
                        CatalogItem.tenant_id == tenant,
                        CatalogItem.in_stock.is_(False),
                    )
                )
            ).scalar_one()
            or 0
        )
        orders = list(
            (
                await db.execute(
                    _scope(select(PosOrder))
                    .where(
                        PosOrder.business_date.isnot(None),
                        PosOrder.business_date >= start,
                        PosOrder.business_date <= end,
                    )
                    .order_by(PosOrder.business_date.desc())
                    .limit(2000)
                )
            ).scalars().all()
        )

    item_qty: Counter[str] = Counter()
    item_revenue: dict[str, float] = {}
    hours = [0] * 24
    for order in orders:
        for item in order.items or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:80]
            if not name:
                continue
            qty = int(item.get("quantity") or 1)
            item_qty[name] += qty
            try:
                item_revenue[name] = item_revenue.get(name, 0.0) + float(
                    item.get("total_price") or 0
                )
            except (TypeError, ValueError):
                pass
        stamp = str(order.opened_at or "")
        if len(stamp) >= 13 and stamp[11:13].isdigit():
            hour = int(stamp[11:13])
            if 0 <= hour < 24:
                hours[hour] += 1
    today_orders, today_revenue = by_day.get(end, (0, 0))
    yday_orders, yday_revenue = by_day.get(yesterday, (0, 0))
    lines = [
        "# Foodics summary",
        as_of_line(),
        f"- Scope: {branch_note} · window: last {days} days ({start} → {end}) · connection: {connection.status}",
        f"- Today: {today_orders} orders · {today_revenue:.2f} revenue",
        f"- Yesterday: {yday_orders} orders · {yday_revenue:.2f} revenue",
        f"- Live queue (unclosed orders): {live_queue}",
        f"- Window: {int(window_orders or 0)} orders · {float(window_revenue or 0):.2f} revenue",
        f"- New customers in last 7 days: {new_customers}",
        f"- Menu items out of stock: {unavailable}",
    ]
    if connection.status != "active":
        lines.append(
            f"- Connection note: Foodics status is '{connection.status}'"
            + (f" ({short(connection.last_error, 120)})" if connection.last_error else "")
        )
    lines.extend(["", "## Top items"])
    if item_qty:
        lines.extend(
            table(
                ["Item", "Quantity", "Item revenue"],
                [
                    [name, qty, f"{item_revenue.get(name, 0.0):.2f}"]
                    for name, qty in item_qty.most_common(8)
                ],
            )
        )
    else:
        lines.append("- no order items in window")
    lines.extend(["", "## Peak hours (orders)"])
    peak = sorted(
        ((hour, count) for hour, count in enumerate(hours) if count),
        key=lambda pair: (-pair[1], pair[0]),
    )[:5]
    if peak:
        lines.append(
            "- " + ", ".join(f"{hour:02d}:00 ({count})" for hour, count in peak)
        )
    else:
        lines.append("- no order timestamps in window")
    return "\n".join(lines)


@register_read_tool
async def sayvors_foodics_menu(
    query: str | None = None,
    location_id: str | None = None,
    limit: int = 25,
) -> str:
    """Synced Foodics menu/products with price and availability.

    Args:
        query: optional name search (case-insensitive substring).
        location_id: optional Google location id (menu is synced
            workspace-wide, not branch-filtered).
        limit: maximum rows (1-100).

    Returns:
        Markdown rows: product, category, price/currency, in stock, active.
    """
    from ...catalog.models import CatalogItem
    from ...integrations.foodics.models import PosProductLink

    tenant = current_tenant()
    limit = clamp_int(limit, 25, 1, 100)
    async with session() as db:
        connection = await _foodics_connection(db, tenant)
        if connection is None:
            return "\n".join(
                ["# Foodics menu", as_of_line(), "", "Foodics is not connected in this workspace."]
            )
        if location_id:
            channel = await resolve_google_channel(db, tenant, location_id)
            if channel is None:
                return no_location_message(location_id)
        stmt = (
            select(PosProductLink, CatalogItem)
            .join(CatalogItem, CatalogItem.id == PosProductLink.catalog_item_id)
            .where(PosProductLink.connection_id == connection.id)
        )
        if query and query.strip():
            stmt = stmt.where(CatalogItem.name.ilike(f"%{query.strip()[:80]}%"))
        rows = list(
            (
                await db.execute(
                    stmt.order_by(
                        PosProductLink.foodics_category, CatalogItem.name
                    ).limit(limit)
                )
            ).all()
        )
    lines = [
        "# Foodics menu",
        as_of_line(),
        "- Menu is synced workspace-wide (not branch-filtered).",
        "",
    ]
    if not rows:
        return "\n".join(lines + ["No synced menu products match this filter."])
    lines.extend(
        table(
            ["Product", "Category", "Price", "Currency", "In stock", "Active", "Catalog id"],
            [
                [
                    short(item.name, 80),
                    link.foodics_category or "Uncategorised",
                    f"{float(item.price):.2f}" if item.price is not None else "-",
                    item.currency or "-",
                    "yes" if item.in_stock else "no",
                    "yes" if item.active else "no",
                    item.id,
                ]
                for link, item in rows
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_foodics_branches() -> str:
    """Synced Foodics branches and their Sayvors location mappings.

    Returns:
        Markdown rows: Foodics branch id/name, mapped Sayvors channel, status.
    """
    from ...channels.models import Channel
    from ...integrations.foodics.models import PosBranchLink

    tenant = current_tenant()
    async with session() as db:
        connection = await _foodics_connection(db, tenant)
        if connection is None:
            return "\n".join(
                ["# Foodics branches", as_of_line(), "", "Foodics is not connected in this workspace."]
            )
        links = list(
            (
                await db.execute(
                    select(PosBranchLink)
                    .where(PosBranchLink.connection_id == connection.id)
                    .order_by(PosBranchLink.foodics_branch_name, PosBranchLink.foodics_branch_id)
                )
            ).scalars().all()
        )
        channel_ids = {link.channel_id for link in links if link.channel_id}
        channels = {}
        if channel_ids:
            channels = {
                c.id: c
                for c in (
                    await db.execute(select(Channel).where(Channel.id.in_(channel_ids)))
                ).scalars().all()
            }
    lines = [
        "# Foodics branches",
        as_of_line(),
        f"- Connection: {connection.status} · Business: {connection.business_name or '-'} · Last sync: {when(connection.last_sync_at)}",
        "",
    ]
    if not links:
        return "\n".join(lines + ["No Foodics branches synced or mapped yet."])
    lines.extend(
        table(
            ["Foodics branch id", "Branch name", "Mapped location", "Mapped channel id"],
            [
                [
                    link.foodics_branch_id,
                    link.foodics_branch_name or "-",
                    location_label(channels[link.channel_id])
                    if link.channel_id in channels
                    else "-",
                    link.channel_id or "-",
                ]
                for link in links
            ],
        )
    )
    return "\n".join(lines)


@register_read_tool
async def sayvors_order_lookup(order_reference: str) -> str:
    """One cached Foodics order by Foodics id, reference or order number.

    Args:
        order_reference: Foodics order id, reference or number.

    Returns:
        Markdown detail: branch, status/delivery status, total, dates and
        items (no customer phone/customer id).
    """
    from ...integrations.foodics.models import PosOrder

    tenant = current_tenant()
    ref = str(order_reference or "").strip()
    if not ref:
        return "An order_reference is required."
    async with session() as db:
        connection = await _foodics_connection(db, tenant)
        if connection is None:
            return "\n".join(
                ["# Order lookup", as_of_line(), "", "Foodics is not connected in this workspace."]
            )
        order = (
            await db.execute(
                select(PosOrder).where(
                    PosOrder.connection_id == connection.id,
                    (PosOrder.foodics_order_id == ref)
                    | (PosOrder.reference == ref)
                    | (PosOrder.number == ref),
                )
            )
        ).scalars().first()
        if order is None:
            return (
                f"Order '{ref}' not found in this workspace's cached Foodics orders. "
                "Use Foodics-ready orders synced by webhook/backfill."
            )
    lines = [
        "# Order",
        as_of_line(),
        f"- Order id: {order.foodics_order_id} · Reference: {order.reference or '-'} · Number: {order.number or '-'}",
        f"- Branch: {order.branch_name or '-'} ({order.branch_id or '-'})",
        f"- Status: {order.status or '-'} · Delivery: {order.delivery_status or '-'}",
        f"- Business date: {order.business_date or '-'} · Opened: {when(_parse_dt(order.opened_at))} · Closed: {when(_parse_dt(order.closed_at))}",
        f"- Total: {f'{float(order.total_price):.2f}' if order.total_price is not None else '-'}",
        "",
        "## Items",
        _order_items_text(order, max_items=20),
        "",
        "- Notes: no customer phone or customer identifier is returned; candidate matching is stated on order_context.",
    ]
    return "\n".join(lines)


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


@register_read_tool
async def sayvors_order_context(
    review_id: str | None = None,
    ticket_id: str | None = None,
    channel_id: str | None = None,
    contact: str | None = None,
    location_id: str | None = None,
    days: int = 7,
) -> str:
    """Recent candidate Foodics orders around a review, ticket, contact or branch.

    Args:
        review_id: internal review id (pairs orders from the mapped branch in
            a ±1 day window around the review).
        ticket_id: support ticket id (±3 day window for the ticket branch).
        channel_id: messaging channel id with contact for hash matching.
        contact: customer phone/contact key used with channel_id.
        location_id: Google location id for recent branch orders.
        days: window for location/contact hints (1-30, default 7).

    Returns:
        Markdown candidate orders (max 5) with branch, status, delivery,
        total and items, plus an explicit identity-match caveat.
    """
    from ...analytics.models import ReviewInsight
    from ...channels.models import Channel
    from ...channels.service import hash_contact_phone
    from ...integrations.foodics.models import PosBranchLink, PosOrder
    from ...tickets.models import Ticket

    tenant = current_tenant()
    days = clamp_int(days, 7, 1, 30)
    async with session() as db:
        connection = await _foodics_connection(db, tenant)
        if connection is None:
            return "\n".join(
                ["# Order context", as_of_line(), "", "Foodics is not connected in this workspace."]
            )
        stmt = select(PosOrder).where(PosOrder.connection_id == connection.id)
        context_note = ""
        caveat = ""
        if review_id:
            review = (
                await db.execute(
                    select(ReviewInsight).where(
                        ReviewInsight.user_id == tenant,
                        (ReviewInsight.id == review_id)
                        | (ReviewInsight.review_id == review_id),
                    )
                )
            ).scalar_one_or_none()
            if review is None:
                return f"Review '{review_id}' not found in this workspace."
            review_dt = review.created_at
            links = list(
                (
                    await db.execute(
                        select(PosBranchLink).where(
                            PosBranchLink.connection_id == connection.id,
                            PosBranchLink.channel_id == review.channel_id,
                        )
                    )
                ).scalars().all()
            )
            branch_ids = {l.foodics_branch_id for l in links}
            if branch_ids:
                stmt = stmt.where(PosOrder.branch_id.in_(branch_ids))
            if review_dt is not None:
                day = review_dt.date()
                stmt = stmt.where(
                    PosOrder.business_date.isnot(None),
                    PosOrder.business_date
                    >= (day - timedelta(days=1)).isoformat(),
                    PosOrder.business_date
                    <= (day + timedelta(days=1)).isoformat(),
                )
            context_note = f"review {review.id} ({when(review_dt)})"
            caveat = (
                "Candidates matched by branch mapping and time window around the review, not confirmed customer identity."
                if branch_ids
                else "No Foodics branch mapping for this review's channel; candidates matched only by time window, not confirmed customer identity."
            )
        elif ticket_id:
            ticket = (
                await db.execute(
                    select(Ticket).where(
                        Ticket.id == ticket_id, Ticket.tenant_id == tenant
                    )
                )
            ).scalar_one_or_none()
            if ticket is None:
                return f"Ticket '{ticket_id}' not found in this workspace."
            links = []
            if ticket.channel_id:
                links = list(
                    (
                        await db.execute(
                            select(PosBranchLink).where(
                                PosBranchLink.connection_id == connection.id,
                                PosBranchLink.channel_id == ticket.channel_id,
                            )
                        )
                    ).scalars().all()
                )
            branch_ids = {l.foodics_branch_id for l in links}
            if branch_ids:
                stmt = stmt.where(PosOrder.branch_id.in_(branch_ids))
            created = ticket.created_at
            if created is not None:
                day = created.date()
                stmt = stmt.where(
                    PosOrder.business_date.isnot(None),
                    PosOrder.business_date
                    >= (day - timedelta(days=3)).isoformat(),
                    PosOrder.business_date
                    <= (day + timedelta(days=3)).isoformat(),
                )
            context_note = f"ticket {ticket.id} ({when(created)})"
            caveat = (
                "Candidates matched by branch mapping and time window around the ticket, not confirmed customer identity."
                if branch_ids
                else "No Foodics branch mapping for this ticket's channel; candidates matched only by time window, not confirmed customer identity."
            )
        elif channel_id and contact:
            digits = "".join(ch for ch in contact if ch.isdigit())
            phone_hash = hash_contact_phone(digits) if len(digits) >= 6 else None
            if not phone_hash:
                return "contact must contain at least 6 digits for hash matching."
            stmt = stmt.where(PosOrder.customer_phone_hash == phone_hash)
            context_note = f"contact hash match on channel {channel_id}"
            caveat = "Matched by the same hashed phone identity the messaging loop uses; no raw phone is exposed."
        elif location_id:
            channel, branch_ids = await _branch_ids_for_location(
                db, connection, location_id, tenant
            )
            if channel is None:
                return no_location_message(location_id)
            if not branch_ids:
                return (
                    f"Location '{location_label(channel)}' has no Foodics branch mapping."
                )
            stmt = stmt.where(PosOrder.branch_id.in_(branch_ids))
            start = (now_utc().date() - timedelta(days=days - 1)).isoformat()
            stmt = stmt.where(
                PosOrder.business_date.isnot(None), PosOrder.business_date >= start
            )
            context_note = f"recent orders for {location_label(channel)} (last {days} days)"
            caveat = "Branch-scoped recent orders; not tied to an individual customer."
        else:
            return (
                "Provide one hint: review_id, ticket_id, channel_id + contact, or location_id."
            )
        orders = list(
            (
                await db.execute(
                    stmt.order_by(
                        PosOrder.business_date.desc().nullslast(),
                        PosOrder.updated_at.desc(),
                    ).limit(5)
                )
            ).scalars().all()
        )

    lines = [
        "# Order context",
        as_of_line(),
        f"- Context: {context_note}",
        f"- Caveat: {caveat}",
        "",
    ]
    if not orders:
        return "\n".join(
            lines
            + [
                "No cached Foodics orders matched this hint. Orders appear only after webhook/backfill sync."
            ]
        )
    lines.extend(
        table(
            ["Date", "Branch", "Status/Delivery", "Total", "Items", "Order id"],
            [
                [
                    order.business_date or "-",
                    order.branch_name or order.branch_id or "-",
                    f"{order.status or '-'}/{order.delivery_status or '-'}",
                    f"{float(order.total_price):.2f}"
                    if order.total_price is not None
                    else "-",
                    _order_items_text(order, max_items=8),
                    order.foodics_order_id,
                ]
                for order in orders
            ],
        )
    )
    return "\n".join(lines)
