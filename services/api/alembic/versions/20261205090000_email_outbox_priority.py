"""email outbox priority

Auth/security mail must not wait behind a newsletter backlog, so the outbox
gains a claim priority and a partial index for the worker's due query.

Revision ID: 20261205090000
Revises: 20261204120000
Create Date: 2026-12-05 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261205090000"
down_revision: Union[str, None] = "20261204120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Idempotent: the target database may already carry the column if a hotfix
    # was applied by hand.
    op.execute(
        "ALTER TABLE email_outbox ADD COLUMN IF NOT EXISTS priority SMALLINT NOT NULL DEFAULT 100"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_email_outbox_priority_due "
        "ON email_outbox (priority, next_attempt_at) WHERE status = 'queued'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_email_outbox_priority_due")
    op.execute("ALTER TABLE email_outbox DROP COLUMN IF EXISTS priority")
