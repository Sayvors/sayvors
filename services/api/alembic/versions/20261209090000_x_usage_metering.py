"""X per-tenant usage metering: day counters + plan/tenant limit columns

X bills the Sayvors app owner per API call, so every X action is counted per
tenant before it is made (channels/x/budget.reserve). This migration adds:

- ``x_usage_daily`` — one row per (tenant, day, action) with units and the
  estimated X bill in micro-USD; the composite PK is also the lock row that
  serializes concurrent reservations.
- ``plans.x_limits`` — monthly X caps per plan (absent key = code default,
  explicit null = unlimited), seeded below for the launch plans.
- ``tenant_subscriptions.x_limits_override`` / ``x_action_bonus`` — an
  admin's per-tenant absolute caps and additive top-up actions.

Idempotent (IF NOT EXISTS / guarded UPDATEs) so a re-run is a no-op.

Revision ID: 20261209090000
Revises: 20261208200000
Create Date: 2026-12-09
"""
from alembic import op

revision = "20261209090000"
down_revision = "20261208200000"
branch_labels = None
depends_on = None

_FREE_TRIAL = (
    '{"dm_create": 50, "post_create": 50, "post_create_with_url": 10, '
    '"media_upload": 50, "post_delete": 50, "mention_read": 500, '
    '"dm_read": 1000, "post_read": 100}'
)
_PRO = (
    '{"dm_create": 200, "post_create": 200, "post_create_with_url": 40, '
    '"media_upload": 200, "post_delete": 200, "mention_read": 2000, '
    '"dm_read": 3000, "post_read": 300}'
)
_ENTERPRISE = (
    '{"dm_create": null, "post_create": null, "post_create_with_url": null, '
    '"media_upload": null, "post_delete": null, "mention_read": null, '
    '"dm_read": null, "post_read": null}'
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE plans ADD COLUMN IF NOT EXISTS x_limits JSONB NOT NULL DEFAULT '{}'"
    )
    op.execute(
        "ALTER TABLE tenant_subscriptions "
        "ADD COLUMN IF NOT EXISTS x_limits_override JSONB NOT NULL DEFAULT '{}'"
    )
    op.execute(
        "ALTER TABLE tenant_subscriptions "
        "ADD COLUMN IF NOT EXISTS x_action_bonus JSONB NOT NULL DEFAULT '{}'"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS x_usage_daily (
            tenant_id VARCHAR(36) NOT NULL,
            day DATE NOT NULL,
            action VARCHAR(32) NOT NULL,
            units INTEGER NOT NULL DEFAULT 0,
            cost_micro_usd INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, day, action)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_x_usage_tenant_action_day "
        "ON x_usage_daily (tenant_id, action, day)"
    )
    # Seed launch-plan caps only where an operator has not set their own.
    for slug, limits in (
        ("free-trial", _FREE_TRIAL),
        ("pro", _PRO),
        ("enterprise", _ENTERPRISE),
    ):
        op.execute(
            f"UPDATE plans SET x_limits = '{limits}'::jsonb "
            f"WHERE slug = '{slug}' AND (x_limits IS NULL OR x_limits = '{{}}'::jsonb)"
        )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_x_usage_tenant_action_day")
    op.execute("DROP TABLE IF EXISTS x_usage_daily")
    op.execute("ALTER TABLE tenant_subscriptions DROP COLUMN IF EXISTS x_action_bonus")
    op.execute("ALTER TABLE tenant_subscriptions DROP COLUMN IF EXISTS x_limits_override")
    op.execute("ALTER TABLE plans DROP COLUMN IF EXISTS x_limits")
