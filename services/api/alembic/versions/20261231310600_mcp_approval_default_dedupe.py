"""Add server-side active-request dedupe fingerprint for MCP approvals (DUR-4).

Approval requests only deduped when the MCP client supplied an optional
``idempotency_key``. A client that omitted it could create identical pending
requests that later executed twice. ``dedupe_hash`` stores a SHA-256
fingerprint of (kind, target, payload, execution_kind, scope); a partial unique
index enforces one ACTIVE request per tenant/fingerprint, while terminal rows
leave the index so a legitimate later repeat can create a fresh request.
Existing rows keep NULL and are unaffected.

Idempotent: ADD COLUMN IF NOT EXISTS / CREATE UNIQUE INDEX IF NOT EXISTS.

Revision ID: 20261231310600
Revises: 20261231310500
Create Date: 2026-12-22
"""
from alembic import op

revision = "20261231310600"
down_revision = "20261231310500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "ADD COLUMN IF NOT EXISTS dedupe_hash VARCHAR(64)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS "
        "uq_mcp_approval_requests_active_dedupe "
        "ON mcp_approval_requests (tenant_id, dedupe_hash) "
        "WHERE status IN ('pending', 'approved', 'queued', 'executing') "
        "AND idempotency_key IS NULL AND dedupe_hash IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX IF EXISTS uq_mcp_approval_requests_active_dedupe"
    )
    op.execute(
        "ALTER TABLE mcp_approval_requests "
        "DROP COLUMN IF EXISTS dedupe_hash"
    )
