"""Create durable monthly summaries for benchmark competitor places.

Revision ID: 20261201140000
Revises: 20261201130000

Stores month-by-month competitor review metadata for long-term history. Rows
are upserted from fetched reviews; old months are never removed when the admin
window shrinks. No raw comment text is stored.
"""
from alembic import op

revision = "20261201140000"
down_revision = "20261201130000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS benchmark_place_monthly_summaries (
            id VARCHAR(36) PRIMARY KEY,
            place_id VARCHAR(36) NOT NULL,
            tenant_id VARCHAR(36) NOT NULL,
            month_start DATE NOT NULL,
            month_end DATE NOT NULL,
            review_count INTEGER NOT NULL DEFAULT 0,
            avg_rating DOUBLE PRECISION,
            rating_counts JSON NOT NULL DEFAULT '{}',
            positive_count INTEGER NOT NULL DEFAULT 0,
            neutral_count INTEGER NOT NULL DEFAULT 0,
            negative_count INTEGER NOT NULL DEFAULT 0,
            replied_count INTEGER NOT NULL DEFAULT 0,
            response_rate DOUBLE PRECISION,
            topic_summary JSON NOT NULL DEFAULT '[]',
            problem_summary JSON NOT NULL DEFAULT '[]',
            coverage_capped BOOLEAN NOT NULL DEFAULT FALSE,
            source_window_days INTEGER,
            computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_bench_place_month "
        "ON benchmark_place_monthly_summaries (place_id, month_start)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_bench_place_month_place "
        "ON benchmark_place_monthly_summaries (place_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_bench_place_month_tenant "
        "ON benchmark_place_monthly_summaries (tenant_id, month_start)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS benchmark_place_monthly_summaries CASCADE")