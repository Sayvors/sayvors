"""credit allowance and per-month snapshots

Adds the per-term monthly AI-credit allowance and the audit table that logs
every month's allowance, spend and wiped leftover.

Revision ID: 20261205150000
Revises: 20261205130000
Create Date: 2026-12-05 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261205150000"
down_revision: Union[str, None] = "20261205130000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tenant_subscription_terms ADD COLUMN IF NOT EXISTS "
        "credit_allowance_cents INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS "
        "credit_allowance_cents INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tenant_subscription_snapshots (
            id VARCHAR(36) PRIMARY KEY,
            term_id VARCHAR(36) NOT NULL REFERENCES tenant_subscription_terms(id) ON DELETE CASCADE,
            tenant_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            month_start TIMESTAMP WITH TIME ZONE NOT NULL,
            month_end TIMESTAMP WITH TIME ZONE NOT NULL,
            allowance_cents INTEGER NOT NULL DEFAULT 0,
            spent_cents INTEGER NOT NULL DEFAULT 0,
            leftover_cents INTEGER NOT NULL DEFAULT 0,
            balance_after_cents INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tenant_subscription_snapshots_term_month "
        "ON tenant_subscription_snapshots (term_id, month_start)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tenant_subscription_snapshots_tenant_id "
        "ON tenant_subscription_snapshots (tenant_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tenant_subscription_snapshots_term_month "
        "ON tenant_subscription_snapshots (term_id, month_start)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tenant_subscription_snapshots")
    op.execute(
        "ALTER TABLE tenant_subscription_terms DROP COLUMN IF EXISTS credit_allowance_cents"
    )
    op.execute(
        "ALTER TABLE tenant_subscriptions DROP COLUMN IF EXISTS credit_allowance_cents"
    )
