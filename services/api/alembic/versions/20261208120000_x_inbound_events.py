"""x inbound events: raw webhook ledger and activity subscriptions

The raw row is the replay/debug ledger (X retries and duplicates deliveries,
keyed by event_uuid); the subscription row is the per-account XAA registration
so connect/disconnect can reconcile it without re-listing X.

Revision ID: 20261208120000
Revises: 20261207170000
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "20261208120000"
down_revision = "20261207170000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "x_webhook_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("event_uuid", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_x_webhook_events_event_uuid",
        "x_webhook_events",
        ["event_uuid"],
        unique=True,
    )
    op.create_index(
        "ix_x_webhook_events_event_type", "x_webhook_events", ["event_type"]
    )

    op.create_table(
        "x_activity_subscriptions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("channel_id", sa.String(36), nullable=False),
        sa.Column("subscription_id", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_x_activity_subscriptions_channel_id",
        "x_activity_subscriptions",
        ["channel_id"],
    )
    op.create_index(
        "ix_x_activity_subscriptions_subscription_id",
        "x_activity_subscriptions",
        ["subscription_id"],
        unique=True,
    )
    op.create_index(
        "uq_x_activity_channel_event",
        "x_activity_subscriptions",
        ["channel_id", "event_type"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_x_activity_channel_event", table_name="x_activity_subscriptions"
    )
    op.drop_index(
        "ix_x_activity_subscriptions_subscription_id",
        table_name="x_activity_subscriptions",
    )
    op.drop_index(
        "ix_x_activity_subscriptions_channel_id",
        table_name="x_activity_subscriptions",
    )
    op.drop_table("x_activity_subscriptions")

    op.drop_index("ix_x_webhook_events_event_type", table_name="x_webhook_events")
    op.drop_index("ix_x_webhook_events_event_uuid", table_name="x_webhook_events")
    op.drop_table("x_webhook_events")
