"""Geo-grid rank tracking runs

Creates ``local_rank_runs``: one sampled grid per (location, keyword) with
per-point ranks, summary shares and the provider actually used. Bounded by a
monthly request cap because every point is a billed Places search.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261210100000
Revises: 20261209130000
Create Date: 2026-12-10
"""
from alembic import op

revision = "20261210100000"
down_revision = "20261209130000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS local_rank_runs (
            id VARCHAR(36) NOT NULL PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            channel_id VARCHAR(36) NOT NULL,
            keyword VARCHAR(120) NOT NULL,
            grid_size INTEGER NOT NULL DEFAULT 5,
            radius_m INTEGER NOT NULL DEFAULT 3000,
            center_lat DOUBLE PRECISION,
            center_lng DOUBLE PRECISION,
            place_id VARCHAR(64),
            avg_rank DOUBLE PRECISION,
            top3_share DOUBLE PRECISION,
            found_share DOUBLE PRECISION,
            points JSON NOT NULL DEFAULT '[]',
            source VARCHAR(12) NOT NULL DEFAULT 'places',
            status VARCHAR(12) NOT NULL DEFAULT 'done',
            cost_requests INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_local_rank_runs_channel_created "
        "ON local_rank_runs (channel_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_local_rank_runs_tenant_created "
        "ON local_rank_runs (tenant_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_local_rank_runs_tenant_id "
        "ON local_rank_runs (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_local_rank_runs_channel_id "
        "ON local_rank_runs (channel_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS local_rank_runs")
