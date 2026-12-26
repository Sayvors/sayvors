"""Audit request leads from the public website audit form webhook.

Creates ``audit_requests`` with unique delivery/email idempotency keys and
admin listing indexes. Idempotent (IF NOT EXISTS).

Revision ID: 20261231370000
Revises: 20261231360000
Create Date: 2026-12-26
"""
from alembic import op

revision = "20261231370000"
down_revision = "20261231360000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS audit_requests ("
        "id VARCHAR(36) PRIMARY KEY, "
        "delivery_id VARCHAR(128), "
        "event VARCHAR(64) NOT NULL DEFAULT 'audit.requested', "
        "name VARCHAR(120) NOT NULL, "
        "email VARCHAR(320) NOT NULL, "
        "mobile VARCHAR(32) NOT NULL, "
        "locale VARCHAR(8) NOT NULL DEFAULT 'en', "
        "place_id VARCHAR(255), "
        "no_business_yet BOOLEAN NOT NULL DEFAULT false, "
        "gmaps_link VARCHAR(1000), "
        "source_page VARCHAR(500), "
        "source_user_agent VARCHAR(500), "
        "source_ip VARCHAR(64), "
        "status VARCHAR(24) NOT NULL DEFAULT 'received', "
        "received_at TIMESTAMPTZ, "
        "raw_payload JSON NOT NULL DEFAULT '{}', "
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
        "CONSTRAINT uq_audit_requests_delivery UNIQUE (delivery_id), "
        "CONSTRAINT uq_audit_requests_email UNIQUE (email)"
        ")"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_requests_created_at "
        "ON audit_requests (created_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_requests_status "
        "ON audit_requests (status)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS audit_requests")
