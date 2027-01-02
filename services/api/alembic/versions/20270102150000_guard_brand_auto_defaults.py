"""Guard brand: track manual overrides for auto-derived countries/domains.

Search countries and official website domains are derived from the tenant's
connected Google locations by default; these flags keep an operator's explicit
choice from being overwritten on the next location sync.

Idempotent (IF NOT EXISTS).

Revision ID: 20270102150000
Revises: 20261231420000
"""
from alembic import op

revision = "20270102150000"
down_revision = "20261231420000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE guard_brands "
        "ADD COLUMN IF NOT EXISTS region_codes_manual BOOLEAN NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE guard_brands "
        "ADD COLUMN IF NOT EXISTS official_domains_manual BOOLEAN NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE guard_brands DROP COLUMN IF EXISTS region_codes_manual")
    op.execute("ALTER TABLE guard_brands DROP COLUMN IF EXISTS official_domains_manual")
