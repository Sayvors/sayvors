"""permanent handoff short-link map

The public review reply now carries a short link (``/r/<code>``). Handoff
codes rotate when they expire, so the link needs its own append-only
code -> tenant mapping to keep working for the life of the review.

Revision ID: 20261206150000
Revises: 20261205150000
Create Date: 2026-12-06 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261206150000"
down_revision: Union[str, None] = "20261205150000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # IF NOT EXISTS so a re-run (or a database that already has the table from
    # a previous partial deploy) is a no-op, per the migration rules.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS handoff_links (
            code VARCHAR(16) PRIMARY KEY,
            tenant_id VARCHAR(36) NOT NULL,
            issue_id VARCHAR(36) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_handoff_links_tenant_id "
        "ON handoff_links (tenant_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_handoff_links_issue_id "
        "ON handoff_links (issue_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS handoff_links")
