"""Audit request worker state, report storage and email tracking.

Adds lease/retry/status columns, audit report snapshot/keys and email
bookkeeping to ``audit_requests`` so the background audit worker can claim
leads safely and the admin page can show progress/download results.
Idempotent (IF NOT EXISTS).

Revision ID: 20261231380000
Revises: 20261231370000
Create Date: 2026-12-26
"""
from alembic import op

revision = "20261231380000"
down_revision = "20261231370000"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("next_attempt_at", "TIMESTAMPTZ"),
    ("claimed_at", "TIMESTAMPTZ"),
    ("claimed_by", "VARCHAR(64)"),
    ("started_at", "TIMESTAMPTZ"),
    ("completed_at", "TIMESTAMPTZ"),
    ("last_error", "TEXT"),
    ("audit_report", "JSON NOT NULL DEFAULT '{}'"),
    ("report_html_key", "VARCHAR(300)"),
    ("report_pdf_key", "VARCHAR(300)"),
    ("report_generated_at", "TIMESTAMPTZ"),
    ("email_status", "VARCHAR(24) NOT NULL DEFAULT 'pending'"),
    ("email_error", "TEXT"),
    ("emailed_at", "TIMESTAMPTZ"),
    ("email_outbox_id", "VARCHAR(36)"),
)


def upgrade() -> None:
    for column, ddl in _COLUMNS:
        op.execute(
            f"ALTER TABLE audit_requests ADD COLUMN IF NOT EXISTS {column} {ddl}"
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_requests_status_due "
        "ON audit_requests (status, next_attempt_at)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_audit_requests_status_due")
    for column, _ddl in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE audit_requests DROP COLUMN IF EXISTS {column}")
