"""DM reliability columns: resend history, multipart reply plan/progress.

Adds:
  * channel_messages.superseded_by_message_id - marks a failed outbound row
    as superseded after a successful resend, keeping it as failed history.
  * channel_messages.reply_part_key - stable per-part key so WhatsApp
    multi-part recovery skips parts that were already delivered.
  * channel_messages.ai_reply_plan - encrypted JSON plan of rendered reply
    parts so retries send the exact remaining parts.

Idempotent (IF NOT EXISTS), safe to re-run.

Revision ID: 20261230120000
Revises: 20261229120000
Create Date: 2026-12-17
"""
from alembic import op

revision = "20261230120000"
down_revision = "20261229120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE channel_messages "
        "ADD COLUMN IF NOT EXISTS superseded_by_message_id VARCHAR(36)"
    )
    op.execute(
        "ALTER TABLE channel_messages "
        "ADD COLUMN IF NOT EXISTS reply_part_key VARCHAR(220)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_channel_messages_reply_part_key "
        "ON channel_messages (reply_part_key)"
    )
    op.execute(
        "ALTER TABLE channel_messages "
        "ADD COLUMN IF NOT EXISTS ai_reply_plan TEXT"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_channel_messages_reply_part_key")
    op.execute(
        "ALTER TABLE channel_messages "
        "DROP COLUMN IF EXISTS ai_reply_plan"
    )
    op.execute(
        "ALTER TABLE channel_messages "
        "DROP COLUMN IF EXISTS reply_part_key"
    )
    op.execute(
        "ALTER TABLE channel_messages "
        "DROP COLUMN IF EXISTS superseded_by_message_id"
    )
