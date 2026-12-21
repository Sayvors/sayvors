"""Exact money units for the AI-credit wallet and ledger.

Canonical storage is **micro-USD** integers: 1 USD = 1,000,000 micro-USD and
1 cent = 10,000 micro-USD. Usage rows, holds and wallet balances all settle
at this precision, so a small call is never rounded up to a whole cent and a
month of small calls accumulates only its real cost. Legacy ``*_cents``
columns are kept as whole-cent snapshots for older screens/APIs and are
derived from the micro value, never used as the authoritative balance.
"""
from __future__ import annotations

from .models import BillingEvent

MICRO_USD_PER_CENT = 10_000


def cents_to_micro(cents: int | float | None) -> int:
    return int(round(float(cents or 0) * MICRO_USD_PER_CENT))


def micro_to_cents_floor(micro_usd: int | None) -> int:
    return int(micro_usd or 0) // MICRO_USD_PER_CENT


def micro_to_cents_ceil(micro_usd: int | None) -> int:
    value = max(0, int(micro_usd or 0))
    return (value + MICRO_USD_PER_CENT - 1) // MICRO_USD_PER_CENT


def wallet_micro_usd(user) -> int:
    """Authoritative wallet balance in micro-USD.

    ``None`` means a pre-migration row (or a test fixture seeding only the
    legacy cents column); derive from cents without mutating. If an older
    worker (or legacy code) wrote only ``ai_credit_cents`` after the micro
    cutover, its cents value no longer matches the derived floor of the micro
    snapshot; prefer the explicitly changed cents value so a rolling deploy
    cannot silently lose a grant/charge. Our own writes always keep both
    consistent (micro first, then floor-cent snapshot).
    """
    value = getattr(user, "ai_credit_micro_usd", None)
    cents = getattr(user, "ai_credit_cents", None)
    if value is None:
        return cents_to_micro(cents)
    if cents is not None and int(cents) != micro_to_cents_floor(value):
        return cents_to_micro(cents)
    return int(value)


def set_wallet_micro(user, micro_usd: int) -> None:
    """Write the authoritative balance and its whole-cent display snapshot."""
    value = int(micro_usd)
    user.ai_credit_micro_usd = value
    user.ai_credit_cents = micro_to_cents_floor(value)


def event_amount_micro(event: BillingEvent) -> int:
    value = getattr(event, "amount_micro_usd", None)
    if value is not None:
        return int(value)
    return cents_to_micro(getattr(event, "amount_cents", 0))


def event_reserved_micro(event: BillingEvent) -> int:
    value = getattr(event, "reserved_micro_usd", None)
    if value is not None:
        return int(value)
    return cents_to_micro(getattr(event, "reserved_cents", 0))


def event_balance_after_micro(event: BillingEvent) -> int | None:
    value = getattr(event, "balance_after_micro_usd", None)
    if value is not None:
        return int(value)
    cents = getattr(event, "balance_after_cents", None)
    return cents_to_micro(cents) if cents is not None else None
