"""canonical users.email

Mailboxes are case-insensitive but string comparison is not: the same person
signing up as User@Example.com and later signing in as user@example.com
reached different outcomes (duplicate accounts, failed logins, and a
MultipleResultsFound 500 in social sign-in).

Normalizes existing rows and adds a unique index on lower(email) so the
database itself cannot hold case twins. If normalization would collide two
rows, the migration stops and names them: silently merging accounts is worse
than a failed deploy.

Revision ID: 20261208200000
Revises: 20261208190000
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "20261208200000"
down_revision = "20261208190000"
branch_labels = None
depends_on = None


def _duplicates(conn) -> list[str]:
    rows = conn.execute(sa.text(
        "SELECT lower(trim(email)) AS e FROM users "
        "GROUP BY 1 HAVING count(*) > 1 ORDER BY 1"
    )).fetchall()
    return [r[0] for r in rows]


def upgrade() -> None:
    conn = op.get_bind()
    op.execute(
        "UPDATE users SET email = lower(trim(email)) "
        "WHERE email <> lower(trim(email))"
    )
    dupes = _duplicates(conn)
    if dupes:
        raise RuntimeError(
            "Duplicate emails after case normalization: "
            + ", ".join(dupes)
            + ". Resolve them (same mailbox, several accounts) and re-run."
        )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (lower(email))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_users_email_lower")
