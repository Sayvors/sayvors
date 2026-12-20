"""Persisted chart rollups: monthly rating movement + daily Guard change counts.

Adds:
  * rating_monthly_rollups - per tenant/location-scope/month rating aggregates.
  * rating_rollup_stamps   - per-scope freshness stamp (TTL refresh lock).
  * guard_daily_counts     - per tenant/channel/day Guard change counts,
                             backfilled from existing guard_changes.

Idempotent (IF NOT EXISTS / ON CONFLICT).

Revision ID: 20261231260000
Revises: 20261231250000
Create Date: 2026-12-20
"""
from alembic import op

revision = "20261231260000"
down_revision = "20261231250000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS rating_monthly_rollups ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "scope_channel_id VARCHAR(36) NOT NULL DEFAULT '', "
        "month_start DATE NOT NULL, "
        "reviews_count INTEGER NOT NULL DEFAULT 0, "
        "avg_rating DOUBLE PRECISION, "
        "computed_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_rating_rollup_scope_month "
        "UNIQUE (tenant_id, scope_channel_id, month_start)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_rating_rollup_tenant_month "
        "ON rating_monthly_rollups (tenant_id, month_start)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS rating_rollup_stamps ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "scope_channel_id VARCHAR(36) NOT NULL DEFAULT '', "
        "computed_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_rating_rollup_stamp_scope "
        "UNIQUE (tenant_id, scope_channel_id)"
        ")"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS guard_daily_counts ("
        "id VARCHAR(36) PRIMARY KEY, "
        "tenant_id VARCHAR(36) NOT NULL, "
        "scope_channel_id VARCHAR(36) NOT NULL DEFAULT '', "
        "day DATE NOT NULL, "
        "change_count INTEGER NOT NULL DEFAULT 0, "
        "computed_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_guard_daily_scope_day "
        "UNIQUE (tenant_id, scope_channel_id, day)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_guard_daily_tenant_day "
        "ON guard_daily_counts (tenant_id, day)"
    )
    # Backfill per-channel daily counts from existing Guard changes.
    op.execute(
        "INSERT INTO guard_daily_counts "
        "(id, tenant_id, scope_channel_id, day, change_count, computed_at) "
        "SELECT md5(random()::text || clock_timestamp()::text || gc.tenant_id "
        "|| gc.channel_id || DATE(gc.detected_at)::text), "
        "gc.tenant_id, gc.channel_id, DATE(gc.detected_at), COUNT(*), now() "
        "FROM guard_changes gc "
        "GROUP BY gc.tenant_id, gc.channel_id, DATE(gc.detected_at) "
        "ON CONFLICT (tenant_id, scope_channel_id, day) DO UPDATE "
        "SET change_count = EXCLUDED.change_count, computed_at = now()"
    )
    # Backfill all-locations scope ("").
    op.execute(
        "INSERT INTO guard_daily_counts "
        "(id, tenant_id, scope_channel_id, day, change_count, computed_at) "
        "SELECT md5(random()::text || clock_timestamp()::text || gc.tenant_id "
        "|| DATE(gc.detected_at)::text), "
        "gc.tenant_id, '', DATE(gc.detected_at), COUNT(*), now() "
        "FROM guard_changes gc "
        "GROUP BY gc.tenant_id, DATE(gc.detected_at) "
        "ON CONFLICT (tenant_id, scope_channel_id, day) DO UPDATE "
        "SET change_count = EXCLUDED.change_count, computed_at = now()"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS guard_daily_counts")
    op.execute("DROP TABLE IF EXISTS rating_rollup_stamps")
    op.execute("DROP TABLE IF EXISTS rating_monthly_rollups")
