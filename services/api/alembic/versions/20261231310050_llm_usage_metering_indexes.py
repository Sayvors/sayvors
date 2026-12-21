"""Composite metering indexes for tenant finance and voice usage queries.

Monthly finance sums usage per tenant over a date range; admin voice
overviews filter by purpose over a date range. Both paths grow with the
metering table and need the composite access path at production volume.
Idempotent via IF NOT EXISTS.

Revision ID: 20261231310050
Revises: 20261231310000
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231310050"
down_revision = "20261231310000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_llm_usage_events_tenant_created "
        "ON llm_usage_events (tenant_id, created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_llm_usage_events_purpose_created "
        "ON llm_usage_events (purpose, created_at)"
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX IF EXISTS ix_llm_usage_events_purpose_created"
    )
    op.execute(
        "DROP INDEX IF EXISTS ix_llm_usage_events_tenant_created"
    )
