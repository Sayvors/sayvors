"""Enable scheduled database backups by default.

A production deployment used to create ``admin_backup_config`` with
``enabled = FALSE``, so automated backups stayed off unless an operator found
the admin backup page and flipped it. Change the column default to TRUE and
enable the existing singleton row (scheduling its next run if needed) while
leaving any other future queue state untouched.

Idempotent: safe to re-run. ``downgrade`` restores only the column default;
it does not silently disable an operator's enabled schedule.

Revision ID: 20261231310200
Revises: 20261231310100
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231310200"
down_revision = "20261231310100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE admin_backup_config ALTER COLUMN enabled SET DEFAULT TRUE"
    )
    op.execute(
        """
        UPDATE admin_backup_config
        SET enabled = TRUE,
            next_run_at = COALESCE(
                next_run_at,
                now() + make_interval(hours => interval_hours)
            )
        WHERE id = 'default'
          AND enabled = FALSE
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE admin_backup_config ALTER COLUMN enabled SET DEFAULT FALSE"
    )
