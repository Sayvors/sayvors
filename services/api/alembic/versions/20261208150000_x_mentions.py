"""x_mentions

Public mentions/replies/quotes/reposts of a connected X account, with the
draft-first reply state. Unique (channel_id, post_id) makes webhook + polling
ingestion idempotent; the two composite indexes serve the hub list.

Revision ID: 20261208150000
Revises: 20261208120000
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "20261208150000"
down_revision = "20261208120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "x_mentions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("channel_id", sa.String(36), nullable=False),
        sa.Column("post_id", sa.String(64), nullable=False),
        sa.Column("author_id", sa.String(64), nullable=False),
        sa.Column("author_username", sa.String(64), nullable=True),
        sa.Column("author_name", sa.String(120), nullable=True),
        sa.Column("text", sa.Text, nullable=False, server_default=""),
        sa.Column("kind", sa.String(16), nullable=False, server_default="mention"),
        sa.Column("conversation_id", sa.String(64), nullable=True),
        sa.Column("in_reply_to_post_id", sa.String(64), nullable=True),
        sa.Column("referenced_post_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="new"),
        sa.Column("draft_text", sa.Text, nullable=True),
        sa.Column("reply_post_id", sa.String(64), nullable=True),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
    )
    op.create_index("ix_x_mentions_channel_id", "x_mentions", ["channel_id"])
    op.create_index("ix_x_mentions_status", "x_mentions", ["status"])
    op.create_index(
        "ix_x_mentions_channel_created", "x_mentions", ["channel_id", "created_at"]
    )
    op.create_index(
        "ix_x_mentions_channel_status", "x_mentions", ["channel_id", "status"]
    )
    op.create_index(
        "uq_x_mentions_channel_post", "x_mentions", ["channel_id", "post_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_x_mentions_channel_post", table_name="x_mentions")
    op.drop_index("ix_x_mentions_channel_status", table_name="x_mentions")
    op.drop_index("ix_x_mentions_channel_created", table_name="x_mentions")
    op.drop_index("ix_x_mentions_status", table_name="x_mentions")
    op.drop_index("ix_x_mentions_channel_id", table_name="x_mentions")
    op.drop_table("x_mentions")
