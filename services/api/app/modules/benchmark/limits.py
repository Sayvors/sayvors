"""One review-window policy for every benchmark data path.

The comparison window is an operational decision, not a product preference: the
worker, the read handlers, the theme samples and the UI labels must all agree,
otherwise a competitor column can describe a different period from the owner's
column. This module is dependency-free so both the admin config service and the
scrapers can import it without a cycle.

Rules:

- The window is always one of ``ALLOWED_REVIEW_WINDOWS``. A stale or malformed
  DB value falls back to ``DEFAULT_REVIEW_WINDOW_DAYS`` instead of becoming an
  unbounded fetch.
- ``MAX_REVIEWS_PER_PLACE`` is the upper safety ceiling for reviews one place
  may contribute. Admin sets the actual cap in benchmark config; this constant
  is the maximum allowed value.
- ``None`` never means "all history". Every caller resolves it through
  :func:`review_window_days`.
"""
from __future__ import annotations

from typing import Any

# 90 days is long enough to show momentum for a normal business and short
# enough that a 22k-review listing stays a bounded scrape.
DEFAULT_REVIEW_WINDOW_DAYS = 90
ALLOWED_REVIEW_WINDOWS: tuple[int, ...] = (30, 60, 90, 365)
# Upper safety ceiling; admin-controlled config can set any value up to this.
MAX_REVIEWS_PER_PLACE = 20000

_SHORT_LABELS = {30: "30 days", 60: "60 days", 90: "90 days", 365: "1 year"}


def reviews_per_place_limit(config: Any = None, source: str = "") -> int:
    """Resolve the admin's per-place review cap for one fetch.

    The admin value is authoritative up to the safety ceiling. Outscraper is
    billed per review, so it keeps its own much lower cap regardless of the
    admin setting.
    """
    raw = getattr(config, "max_reviews_per_place", MAX_REVIEWS_PER_PLACE) if config is not None else MAX_REVIEWS_PER_PLACE
    try:
        cap = int(raw)
    except (TypeError, ValueError):
        cap = MAX_REVIEWS_PER_PLACE
    cap = max(1, min(cap, MAX_REVIEWS_PER_PLACE))
    if str(source or "").strip().lower() == "outscraper":
        return min(cap, 10)
    return cap


def review_window_days(config: Any = None) -> int:
    """Resolve the configured window, clamped to an allowed value.

    ``getattr`` keeps this safe for test doubles and for a row read before the
    migration that added the column, so a missing attribute can never turn the
    window into ``None`` (which providers would read as unlimited).
    """
    raw = getattr(config, "review_window_days", None) if config is not None else None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_REVIEW_WINDOW_DAYS
    return value if value in ALLOWED_REVIEW_WINDOWS else DEFAULT_REVIEW_WINDOW_DAYS


def normalize_window(days: int | None) -> int:
    """Clamp an explicit ``days`` argument; ``None`` means the default window."""
    try:
        value = int(days) if days is not None else DEFAULT_REVIEW_WINDOW_DAYS
    except (TypeError, ValueError):
        return DEFAULT_REVIEW_WINDOW_DAYS
    return value if value in ALLOWED_REVIEW_WINDOWS else DEFAULT_REVIEW_WINDOW_DAYS


def window_label(days: int) -> str:
    """Short UI label for a window: "Last 90 days", "Last 1 year"."""
    return f"Last {_SHORT_LABELS.get(int(days), f'{int(days)} days')}"
