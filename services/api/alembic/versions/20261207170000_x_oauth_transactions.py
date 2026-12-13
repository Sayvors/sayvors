"""x_oauth_transactions

Server-side OAuth state for the X connection: the browser only ever carries an
opaque state; the tenant, PKCE verifier and expiry live here, hashed and
one-time.

Revision ID: 20261207170000
Revises: 20261207160000
Create Date: 2026-12-07
"""
from alembic import op
import sqlalchemy as sa

revision = "20261207170000"
down_revision = "20261207160000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "x_oauth_transactions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("code_verifier", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_x_oauth_transactions_tenant_id", "x_oauth_transactions", ["tenant_id"]
    )
    op.create_index(
        "ix_x_oauth_transactions_status", "x_oauth_transactions", ["status"]
    )
    op.create_index(
        "ix_x_oauth_transactions_state_hash",
        "x_oauth_transactions",
        ["state_hash"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_x_oauth_transactions_state_hash", table_name="x_oauth_transactions"
    )
    op.drop_index("ix_x_oauth_transactions_status", table_name="x_oauth_transactions")
    op.drop_index(
        "ix_x_oauth_transactions_tenant_id", table_name="x_oauth_transactions"
    )
    op.drop_table("x_oauth_transactions")
