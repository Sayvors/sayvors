"""Shared helpers for the MCP read tools."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any, Iterable

from sqlalchemy import select

from ..auth import current_tenant
from ..scope import is_channel_allowed
from ..tooling import decode_cursor, encode_cursor, escape_cell


def session():
    from ....database import async_session

    return async_session()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def when(value: datetime | date | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, datetime):
        dt = as_utc(value)
        return dt.strftime("%Y-%m-%d %H:%M")
    return value.isoformat()


def clamp_int(value, default: int, low: int, high: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(parsed, high))


def clamp_days(value, default: int = 30, *, high: int = 365) -> int:
    return clamp_int(value, default, 1, high)


def short(value: Any, length: int = 120) -> str:
    text = escape_cell(value)
    if len(text) <= length:
        return text
    return text[: max(0, length - 1)].rstrip() + "…"


def table(headers: Iterable[str], rows: Iterable[Iterable[Any]]) -> list[str]:
    """Markdown table with every cell escaped; an empty table says so."""
    lines = [
        "| " + " | ".join(str(h) for h in headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    count = 0
    for row in rows:
        lines.append("| " + " | ".join(escape_cell(cell) for cell in row) + " |")
        count += 1
    if count == 0:
        return ["- none"]
    return lines


def percent(part: float | int | None, whole: float | int | None) -> str:
    if whole in (None, 0) or part is None:
        return "-"
    return f"{round(float(part) * 100 / float(whole), 1)}%"


def mask_contact(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return "-"
    if "@" in text:
        local, _, domain = text.partition("@")
        return f"{local[:2]}***@{domain}"
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 4:
        return f"***{digits[-4:]}"
    if len(text) <= 4:
        return "***"
    return f"{text[:2]}…{text[-2:]}"


def metadata(channel) -> dict:
    try:
        value = json.loads(getattr(channel, "metadata_json", None) or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def location_label(channel) -> str:
    return getattr(channel, "display_name", None) or getattr(channel, "listing_key", None) or getattr(channel, "id", "-")


async def resolve_google_channel(db, tenant: str, location_id: str):
    """Resolve one owned Google location by channel id, listing key or location id."""
    from ...channels.models import Channel

    ident = str(location_id or "").strip()
    if not ident:
        return None
    rows = (
        await db.execute(
            select(Channel)
            .where(
                Channel.user_id == tenant,
                Channel.platform == "google_reviews",
            )
            .order_by(Channel.created_at)
        )
    ).scalars().all()
    for row in rows:
        if row.id == ident and is_channel_allowed(row.id):
            return row
    for row in rows:
        meta = metadata(row)
        if (
            str(meta.get("location_id") or "") == ident
            and is_channel_allowed(row.id)
        ):
            return row
    for row in rows:
        if row.listing_key == ident and is_channel_allowed(row.id):
            return row
    return None


async def resolve_channel(db, tenant: str, channel_id: str):
    from ...channels.models import Channel

    if not channel_id:
        return None
    row = (
        await db.execute(
            select(Channel).where(
                Channel.id == str(channel_id),
                Channel.user_id == tenant,
            )
        )
    ).scalar_one_or_none()
    if row is None or not is_channel_allowed(row.id):
        return None
    return row


def no_location_message(location_id: str) -> str:
    return f"No location '{location_id}' in this workspace. Use sayvors_list_locations."


def cursor_for(created_at: datetime | None, row_id: str) -> str:
    dt = as_utc(created_at) or now_utc()
    return encode_cursor({"t": dt.isoformat(), "id": str(row_id)})


def parse_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    if not cursor:
        return None
    try:
        data = decode_cursor(cursor)
        raw_t = str(data.get("t") or "")
        ident = str(data.get("id") or "")
        parsed = datetime.fromisoformat(raw_t)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        if not ident:
            raise ValueError
        return parsed, ident
    except Exception as exc:  # noqa: BLE001 - malformed cursor is a client error
        raise ValueError(
            "Invalid cursor. Omit the cursor to start from the newest page."
        ) from exc


def as_of_line() -> str:
    return f"_As of {now_utc().strftime('%Y-%m-%d %H:%M')} UTC_"
