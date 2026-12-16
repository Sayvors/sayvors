"""Email outbox attachments

The monthly report email carries the report PDF(s) as Resend attachments.
Store the attachment list (filename + base64 content) on the outbox row so
retries send the same bytes.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261228100000
Revises: 20261227100000
Create Date: 2026-12-16
"""
from alembic import op

revision = "20261228100000"
down_revision = "20261227100000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE email_outbox "
        "ADD COLUMN IF NOT EXISTS attachments JSONB NOT NULL DEFAULT '[]'::jsonb"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE email_outbox DROP COLUMN IF EXISTS attachments")
