"""subscription terms (manual / wire billing)

Adds the paid-term fields to tenant_subscriptions and the immutable term
history that finance reconciles. Idempotent: a database that already got a
hotfix column by hand keeps it.

Revision ID: 20261205130000
Revises: 20261205090000
Create Date: 2026-12-05 13:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261205130000"
down_revision: Union[str, None] = "20261205090000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS interval_months INTEGER")
    op.execute("ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS paid_amount_cents INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS auto_renew BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS payment_method VARCHAR(20)")
    op.execute("ALTER TABLE tenant_subscriptions ADD COLUMN IF NOT EXISTS last_payment_reference VARCHAR(120)")
    op.execute(
        "ALTER TABLE platform_config ADD COLUMN IF NOT EXISTS "
        "subscription_grace_days INTEGER NOT NULL DEFAULT 3"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tenant_subscription_terms (
            id VARCHAR(36) PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan_id VARCHAR(36),
            plan_slug VARCHAR(40) NOT NULL,
            plan_name VARCHAR(80) NOT NULL,
            months INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL DEFAULT 0,
            monthly_amount_cents INTEGER NOT NULL DEFAULT 0,
            period_start TIMESTAMP WITH TIME ZONE NOT NULL,
            period_end TIMESTAMP WITH TIME ZONE NOT NULL,
            payment_method VARCHAR(20),
            payment_reference VARCHAR(120),
            note TEXT,
            idempotency_key VARCHAR(160),
            created_by VARCHAR(64),
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tenant_subscription_terms_tenant_id "
        "ON tenant_subscription_terms (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tenant_subscription_terms_tenant_start "
        "ON tenant_subscription_terms (tenant_id, period_start)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tenant_subscription_terms_idem "
        "ON tenant_subscription_terms (tenant_id, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tenant_subscription_terms")
    op.execute("ALTER TABLE platform_config DROP COLUMN IF EXISTS subscription_grace_days")
    for column in (
        "interval_months",
        "paid_amount_cents",
        "auto_renew",
        "cancel_at_period_end",
        "payment_method",
        "last_payment_reference",
    ):
        op.execute(f"ALTER TABLE tenant_subscriptions DROP COLUMN IF EXISTS {column}")
