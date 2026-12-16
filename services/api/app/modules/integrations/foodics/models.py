"""Foodics POS integration storage: per-tenant connections + OAuth state.

A Foodics access token never expires (it can be revoked by the merchant), so
the connection row is the lifecycle: ``active`` until Foodics answers 401/403,
then ``needs_reauth`` until the tenant reconnects. One connection per tenant
in v1 - a restaurant group with several Foodics businesses can be split into
tenants, and keeping the unique constraint simple avoids "which token do I
use?" ambiguity everywhere downstream.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ....database import Base


class FoodicsOAuthTransaction(Base):
    """Server-side OAuth state: tenant binding, browser binding, one-time use.

    The browser carries only an opaque ``state``; its hash lives here with the
    tenant and a hash of the initiating browser's nonce cookie, so a planted
    state can neither choose the tenant nor complete on another browser.
    """

    __tablename__ = "foodics_oauth_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    browser_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class PosConnection(Base):
    """One merchant's authorized POS connection (Foodics today).

    ``access_token`` is encrypted with the channel key, exactly like every
    other provider token we hold - it never leaves the server in clear.
    ``metadata_json`` carries provider-specific facts (branch names, last
    whoami) without a migration per field.
    """

    __tablename__ = "pos_connections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", name="uq_pos_connections_tenant_provider"),
        Index("ix_pos_connections_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    # "foodics" today; the row shape is provider-agnostic for a later POS.
    provider: Mapped[str] = mapped_column(String(20), default="foodics")
    business_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    business_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    access_token: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    # active | needs_reauth | revoked
    status: Mapped[str] = mapped_column(String(16), default="active")
    connected_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PosProductLink(Base):
    """A Foodics product mirrored into one Sayvors catalog item.

    The catalog has no external-id column, so this link is the sync's
    idempotency key (unique per connection+product). ``payload_hash`` makes an
    unchanged product cost no write, and ``catalog_item_id`` is SET NULL when
    the item is deleted by hand - the next pass recreates it.
    """

    __tablename__ = "pos_product_links"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "foodics_product_id",
            name="uq_pos_product_links_connection_product",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pos_connections.id", ondelete="CASCADE"), index=True
    )
    foodics_product_id: Mapped[str] = mapped_column(String(64))
    catalog_item_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("catalog_items.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    foodics_updated_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The Foodics category name, snapshotted so the hub's Menu tab can group
    # products without a live Foodics call.
    foodics_category: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PosBranchLink(Base):
    """A Foodics branch mapped to one Sayvors location channel.

    One branch maps to at most one channel (and the UI shows unmapped
    branches too). ``channel_id`` is SET NULL on channel deletion: the mapping
    becomes unmapped again rather than vanishing or blocking the delete.
    Branch names are a snapshot - Foodics renames are picked up on the next
    branch sync.
    """

    __tablename__ = "pos_branch_links"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "foodics_branch_id",
            name="uq_pos_branch_links_connection_branch",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pos_connections.id", ondelete="CASCADE"), index=True
    )
    foodics_branch_id: Mapped[str] = mapped_column(String(64))
    foodics_branch_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    channel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PosOrder(Base):
    """A Foodics order, cached for customer lookup in conversations.

    Orders are the single most-asked thing in restaurant DMs ("where is my
    order?"), so a bounded local copy answers instantly. Keyed by
    (connection, Foodics order id) so a webhook and a backfill never twin a
    row. ``customer_phone_hash`` is the match key against an inbound contact -
    the raw phone is never stored.
    """

    __tablename__ = "pos_orders"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "foodics_order_id", name="uq_pos_orders_connection_order"
        ),
        Index("ix_pos_orders_customer", "connection_id", "customer_phone_hash"),
        Index("ix_pos_orders_business_date", "connection_id", "business_date"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pos_connections.id", ondelete="CASCADE"), index=True
    )
    foodics_order_id: Mapped[str] = mapped_column(String(64))
    reference: Mapped[str | None] = mapped_column(String(32), nullable=True)
    number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    branch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    branch_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    delivery_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    total_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    business_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    customer_phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    items: Mapped[list] = mapped_column(JSON, default=list)
    opened_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_updated_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class PosCustomer(Base):
    """A Foodics customer, cached for guest context in conversations.

    Keyed by (connection, Foodics customer id). ``phone_hash`` is the match key
    against an inbound contact; the raw phone is never stored here. Loyalty is
    a flag plus an optional balance - the balance is only set when Foodics
    actually sends it, never estimated.
    """

    __tablename__ = "pos_customers"
    __table_args__ = (
        UniqueConstraint(
            "connection_id", "foodics_customer_id",
            name="uq_pos_customers_connection_customer",
        ),
        Index("ix_pos_customers_phone", "connection_id", "phone_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    connection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pos_connections.id", ondelete="CASCADE"), index=True
    )
    foodics_customer_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_order_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    loyalty_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    loyalty_points: Mapped[float | None] = mapped_column(Float, nullable=True)
    provider_updated_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class FoodicsWebhookEvent(Base):
    """One raw Foodics webhook delivery, kept for replay and debugging.

    Foodics sends no event id, so ``dedupe_key`` is derived from the entity
    identity and its timestamp (falling back to a body hash): two identical
    deliveries are the same event and are stored once. Foodics retries twice
    and blocks a URL that errors 100 times in a minute, so the ingress only
    writes this row and the outbox row, then answers 200.
    """

    __tablename__ = "foodics_webhook_events"
    __table_args__ = (
        Index("ix_foodics_webhook_events_received", "received_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    business_ref: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Which tenant connection the event was routed to (NULL = unknown
    # business, kept for debugging but never applied anywhere).
    connection_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # Normalized summary written by the worker (ids, branch, status, totals,
    # phone hash - never raw personal data).
    normalized: Mapped[dict | None] = mapped_column(JSON, nullable=True)
