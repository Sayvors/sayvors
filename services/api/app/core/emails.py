"""One canonical form for an email address, everywhere it is stored or looked up.

Mailboxes are case-insensitive in practice but string comparison is not: the
same person signing up as ``User@Example.com`` and later signing in as
``user@example.com`` must reach the same account. Canonicalizing at every
write and lookup (plus a unique index on the lowered column) is what makes
that true, and what stops a social sign-in's ``lower()`` lookup from finding
two rows and raising.
"""
from __future__ import annotations


def canonical_email(value: str | None) -> str:
    """Stored and compared form: trimmed and lowercase."""
    return (value or "").strip().lower()
