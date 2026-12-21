"""Exact micro-USD wallet/ledger storage + pending usage reaper index.

Per-call whole-cent rounding is eliminated by making micro-USD integers
(1 cent = 10,000 micro-USD) authoritative on users/billing_events and adding
an exact monthly credits sum. Legacy cents columns remain as whole-cent
display snapshots derived from the micro values; the migration backfills
them from existing rows. Idempotent via IF NOT EXISTS / WHERE NULL.

Also indexes llm_usage_events(status, created_at) for the abandoned-pending
usage sweep.

Revision ID: 20261231310100
Revises: 20261231310050
Create Date: 2026-12-21
"""
from alembic import op

revision = "20261231310100"
down_revision = "20261231310050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
        "ai_credit_micro_usd BIGINT"
    )
    op.execute(
        "UPDATE users SET ai_credit_micro_usd = "
        "ai_credit_cents::bigint * 10000 "
        "WHERE ai_credit_micro_usd IS NULL"
    )

    op.execute(
        "ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS "
        "amount_micro_usd BIGINT"
    )
    op.execute(
        "ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS "
        "reserved_micro_usd BIGINT"
    )
    op.execute(
        "ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS "
        "balance_after_micro_usd BIGINT"
    )
    op.execute(
        "UPDATE billing_events SET amount_micro_usd = "
        "amount_cents::bigint * 10000 WHERE amount_micro_usd IS NULL"
    )
    op.execute(
        "UPDATE billing_events SET reserved_micro_usd = "
        "reserved_cents::bigint * 10000 WHERE reserved_micro_usd IS NULL"
    )
    op.execute(
        "UPDATE billing_events SET balance_after_micro_usd = "
        "balance_after_cents::bigint * 10000 "
        "WHERE balance_after_micro_usd IS NULL "
        "AND balance_after_cents IS NOT NULL"
    )

    op.execute(
        "ALTER TABLE tenant_finance_month ADD COLUMN IF NOT EXISTS "
        "credits_used_micro_usd BIGINT"
    )
    op.execute(
        "UPDATE tenant_finance_month SET credits_used_micro_usd = "
        "credits_used_cents::bigint * 10000 "
        "WHERE credits_used_micro_usd IS NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_llm_usage_events_status_created "
        "ON llm_usage_events (status, created_at)"
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX IF EXISTS ix_llm_usage_events_status_created"
    )
    op.execute(
        "ALTER TABLE tenant_finance_month DROP COLUMN IF EXISTS "
        "credits_used_micro_usd"
    )
    op.execute(
        "ALTER TABLE billing_events DROP COLUMN IF EXISTS "
        "balance_after_micro_usd"
    )
    op.execute(
        "ALTER TABLE billing_events DROP COLUMN IF EXISTS reserved_micro_usd"
    )
    op.execute(
        "ALTER TABLE billing_events DROP COLUMN IF EXISTS amount_micro_usd"
    )
    op.execute(
        "ALTER TABLE users DROP COLUMN IF EXISTS ai_credit_micro_usd"
    )
