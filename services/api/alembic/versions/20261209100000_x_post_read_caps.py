"""X metering alignment: post_read caps in post-days + user_read default.

The first metering migration seeded ``post_read`` as a per-request cap. X
actually bills Post reads per Post returned, deduped per resource per UTC
day — and our meter now counts post-days the same way (see
channels/x/budget.py), so the cap must be expressed in post-days:
free-trial 3000 (≈100 tracked Posts read daily for a month), pro 20000.
``user_read`` needs no seed: absent keys fall back to the code default (31 —
one counted read per day). Enterprise keeps its explicit nulls (unlimited).

Idempotent: jsonb merge of a single key, safe to re-run.

Revision ID: 20261209100000
Revises: 20261209090000
Create Date: 2026-12-09
"""
from alembic import op

revision = "20261209100000"
down_revision = "20261209090000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE plans SET x_limits = x_limits || '{\"post_read\": 3000}'::jsonb "
        "WHERE slug = 'free-trial' AND x_limits IS NOT NULL"
    )
    op.execute(
        "UPDATE plans SET x_limits = x_limits || '{\"post_read\": 20000}'::jsonb "
        "WHERE slug = 'pro' AND x_limits IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE plans SET x_limits = x_limits || '{\"post_read\": 100}'::jsonb "
        "WHERE slug = 'free-trial' AND x_limits IS NOT NULL"
    )
    op.execute(
        "UPDATE plans SET x_limits = x_limits || '{\"post_read\": 300}'::jsonb "
        "WHERE slug = 'pro' AND x_limits IS NOT NULL"
    )
