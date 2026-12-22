"""Sayvors-hosted review landing page: location payload, ratings, feedback.

The existing ``ReviewRequest.token`` is the page capability (opaque, single
purpose, URL-safe). Opening the page shows that request's location details;
the rating POST decides the next step:

* 3-5 stars -> return curated starter lines + the listing's Google review
  composer URL (the redirect endpoint records the handoff first);
* 1-2 stars -> capture private encrypted feedback for the tenant instead.

One ``ReviewResponse`` row is upserted per request token, so repeats from a
double tap or a restarted browser stay idempotent under concurrency.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote_plus, urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ..channels.models import Channel
from ..channels.service import (
    decrypt_message_content,
    encrypt_message_content,
    parse_channel_metadata,
)
from ..locations.models import LocationBusinessOverride
from ..locations.service import listing_id_of
from ..media.models import LocationMedia
from ..users.models import User
from .models import ReviewRequest, ReviewResponse
from .review_requests import (
    clean_contact_name,
    create_share_session,
    resolve_review_channel,
    review_share_channel_id,
    review_url_for_channel,
    verify_review_share_token,
)

logger = logging.getLogger(__name__)

MIN_FEEDBACK_CHARS = 4
MAX_FEEDBACK_CHARS = 2000
MAX_TOKEN_LENGTH = 64

# Google review links can be on google.com or a country domain (google.co.uk,
# google.com.sa) plus the short g.page / maps.app.goo.gl hosts. Anything else
# is not a safe redirect target for a public endpoint.
_GOOGLE_HOST_RE = re.compile(
    r"^(?:[a-z0-9-]+\.)*google\.[a-z]{2,3}(\.[a-z]{2,3})?$"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class LandingLocation:
    """Public location identity rendered by the hosted review page.

    ``session_token`` is present only when the page was opened from a stable
    share link. The public URL stays shareable, while subsequent rating and
    feedback calls use this per-visitor token so responses never overwrite
    each other.
    """

    business_name: str
    location: str | None
    category: str | None
    image_url: str | None
    channel: Channel | None
    session_token: str | None = None


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _safe_public_image_url(value) -> str | None:
    """Only allow http(s) or the API's local media proxy as an image source."""
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url:
        return None
    if url.startswith("/media-files/"):
        return f"{settings.PUBLIC_API_URL.rstrip('/')}{url}"[:2000]
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return url[:2000]


def is_safe_google_url(url: str | None) -> bool:
    """Whether ``url`` is an https Google review/maps destination."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    if parts.scheme != "https" or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    host = parts.hostname.lower()
    if host in ("goo.gl", "g.page") or host.endswith((".goo.gl", ".g.page")):
        return True
    if host == "google.com" or host.endswith(".google.com"):
        return True
    return bool(_GOOGLE_HOST_RE.match(host))


def _google_fallback_url(business_name: str, location: str | None) -> str:
    query = " ".join(part for part in (business_name, location) if part).strip()
    if query:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"
    return "https://www.google.com/maps"


def google_review_target(
    row: ReviewRequest,
    channel: Channel | None,
    business_name: str,
    location: str | None,
) -> str:
    """The verified Google destination for this request's listing."""
    candidate = row.review_url or review_url_for_channel(channel)
    if candidate and is_safe_google_url(candidate):
        return candidate
    if candidate:
        logger.warning(
            "Ignoring non-Google review URL for request=%s channel=%s",
            row.id,
            channel.id if channel is not None else None,
        )
    return _google_fallback_url(business_name, location)


async def load_review_request(
    db: AsyncSession, token: str | None
) -> ReviewRequest | None:
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    return (
        await db.execute(
            select(ReviewRequest).where(ReviewRequest.token == token)
        )
    ).scalar_one_or_none()


async def resolve_landing_channel(
    db: AsyncSession, row: ReviewRequest
) -> Channel | None:
    """The channel tied to a sent request, even if it was later disconnected.

    The request carries ``channel_id`` when the ask was created for a specific
    location. If that row still belongs to the tenant it wins so the page
    shows the exact location the customer was asked about; deleted/changed
    channels fall back to the tenant's current active Google channel.
    """
    if row.channel_id:
        channel = await db.get(Channel, row.channel_id)
        if (
            channel is not None
            and channel.user_id == row.user_id
            and channel.platform == "google_reviews"
        ):
            return channel
    return await resolve_review_channel(db, row.user_id, None)


async def _location_identity(
    db: AsyncSession, row: ReviewRequest, channel: Channel | None
) -> tuple[str, str | None, str | None]:
    meta = parse_channel_metadata(channel.metadata_json) if channel else {}
    listing_id = listing_id_of(channel) if channel is not None else None
    name: str | None = None
    if listing_id:
        name = (
            await db.execute(
                select(LocationBusinessOverride.name).where(
                    LocationBusinessOverride.user_id == row.user_id,
                    LocationBusinessOverride.listing_id == listing_id,
                )
            )
        ).scalar_one_or_none()
    if not name and channel is not None:
        name = channel.display_name
    if not name:
        user_name = (
            await db.execute(
                select(User.business_name).where(User.id == row.user_id)
            )
        ).scalar_one_or_none()
        name = user_name
    business_name = (str(name).strip() if name else "")[:120] or "Local business"

    raw_location = meta.get("address") or meta.get("formatted_address")
    location = (str(raw_location).strip()[:300] if raw_location else None) or None
    raw_category = meta.get("category") or meta.get("primary_category")
    if isinstance(raw_category, (dict, list)):
        raw_category = None
    category = (str(raw_category).strip()[:80] if raw_category else None) or None
    return business_name, location, category


async def _location_image_url(
    db: AsyncSession, row: ReviewRequest, channel: Channel | None
) -> str | None:
    if channel is not None:
        listing_id = listing_id_of(channel)
        if listing_id:
            image = (
                await db.execute(
                    select(LocationMedia.image_url)
                    .where(
                        LocationMedia.user_id == row.user_id,
                        LocationMedia.listing_id == listing_id,
                        LocationMedia.status == "published",
                        LocationMedia.type == "PHOTO",
                        LocationMedia.image_url.is_not(None),
                    )
                    .order_by(
                        LocationMedia.is_cover.desc(),
                        LocationMedia.is_profile.desc(),
                        LocationMedia.created_at.asc(),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            safe = _safe_public_image_url(image)
            if safe:
                return safe
        safe_avatar = _safe_public_image_url(channel.avatar_url)
        if safe_avatar:
            return safe_avatar
    return None


async def _resolve_location(
    db: AsyncSession,
    row: ReviewRequest,
    channel: Channel | None,
    *,
    session_token: str | None = None,
) -> LandingLocation:
    name, location, category = await _location_identity(db, row, channel)
    image_url = await _location_image_url(db, row, channel)
    return LandingLocation(
        business_name=name,
        location=location,
        category=category,
        image_url=image_url,
        channel=channel,
        session_token=session_token,
    )


async def _resolve_share_channel(
    db: AsyncSession, token: str
) -> Channel | None:
    """Resolve and verify a stable public-share token to its Google channel."""
    channel_id = review_share_channel_id(token)
    if not channel_id:
        return None
    channel = await db.get(Channel, channel_id)
    if (
        channel is None
        or channel.platform != "google_reviews"
        or not verify_review_share_token(token, channel.id, channel.user_id)
    ):
        return None
    return channel


def _mark_clicked(row: ReviewRequest, now: datetime) -> None:
    if row.clicked_at is None:
        row.clicked_at = now
    if row.status in ("sent", "delivered"):
        row.status = "clicked"


async def get_public_landing(
    db: AsyncSession, token: str
) -> LandingLocation | None:
    """Public page payload; records the first click on the request token.

    A normal request token works as before. A stable ``rs.`` share token
    opens the location and mints a fresh single-visitor request row; the
    returned ``session_token`` is what rating/feedback endpoints accept so
    multiple people opening the same shared link get their own response.
    """
    row = await load_review_request(db, token)
    session_token: str | None = None
    if row is None:
        share_channel = await _resolve_share_channel(db, token)
        if share_channel is None:
            return None
        row = await create_share_session(db, share_channel)
        channel = share_channel
        session_token = row.token
    else:
        channel = await resolve_landing_channel(db, row)
    location = await _resolve_location(
        db, row, channel, session_token=session_token
    )
    if row.clicked_at is None or row.status in ("sent", "delivered"):
        now = datetime.now(timezone.utc)
        _mark_clicked(row, now)
        db.add(row)
        await db.commit()
    return location


def build_review_suggestions(
    rating: int, business_name: str
) -> list[dict[str, str]]:
    """Three short, non-prefilled starter lines for 3-5 star visitors."""
    if rating not in (3, 4, 5):
        return []
    name = (business_name or "this business").strip()[:80]
    if rating == 5:
        return [
            {
                "tag": "Warm & personal",
                "text": (
                    f"Lovely visit to {name}. Warm welcome, great service, "
                    "I'll definitely be back."
                ),
            },
            {
                "tag": "Short & sweet",
                "text": f"Highly recommend {name}. Friendly team and a great experience.",
            },
            {
                "tag": "Highlight the service",
                "text": (
                    f"The team at {name} went out of their way to make us feel welcome. "
                    "Five stars."
                ),
            },
        ]
    if rating == 4:
        return [
            {
                "tag": "Warm & personal",
                "text": (
                    f"Really good experience at {name}. Friendly team and a lovely visit."
                ),
            },
            {
                "tag": "Short & sweet",
                "text": f"Great service and a welcoming atmosphere at {name}. I'd happily return.",
            },
            {
                "tag": "Highlight the service",
                "text": f"The team at {name} looked after us well. Recommended.",
            },
        ]
    return [
        {
            "tag": "Honest & kind",
            "text": f"Good visit to {name}. Friendly service and a solid experience overall.",
        },
        {
            "tag": "Short & sweet",
            "text": f"Nice atmosphere and prompt service at {name}. Worth a visit.",
        },
        {
            "tag": "Room to grow",
            "text": f"Overall a good experience at {name}. I'd come back.",
        },
    ]


async def _upsert_response(
    db: AsyncSession,
    row: ReviewRequest,
    channel: Channel | None,
    *,
    rating: int,
    now: datetime,
    feedback_encrypted: str | None = None,
    feedback_submitted_at: datetime | None = None,
    clear_feedback: bool = False,
) -> None:
    """Atomic insert-or-update keyed by review_request_id (PG + SQLite)."""
    dialect = db.bind.dialect.name if db.bind is not None else "postgresql"
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert

    values = {
        "id": str(uuid.uuid4()),
        "review_request_id": row.id,
        "user_id": row.user_id,
        "channel_id": channel.id if channel is not None else row.channel_id,
        "rating": rating,
        "rated_at": now,
        "created_at": now,
        "updated_at": now,
        "feedback_encrypted": feedback_encrypted,
        "feedback_submitted_at": feedback_submitted_at,
        "google_clicked_at": None,
    }
    stmt = dialect_insert(ReviewResponse).values(**values)
    update_set = {
        "rating": stmt.excluded.rating,
        "rated_at": stmt.excluded.rated_at,
        "updated_at": stmt.excluded.updated_at,
        "channel_id": stmt.excluded.channel_id,
    }
    if feedback_encrypted is not None:
        update_set["feedback_encrypted"] = stmt.excluded.feedback_encrypted
        update_set["feedback_submitted_at"] = stmt.excluded.feedback_submitted_at
    elif clear_feedback:
        update_set["feedback_encrypted"] = None
        update_set["feedback_submitted_at"] = None
    stmt = stmt.on_conflict_do_update(
        index_elements=["review_request_id"],
        set_=update_set,
    )
    await db.execute(stmt)
    if row.clicked_at is None or row.status in ("sent", "delivered"):
        _mark_clicked(row, now)
        db.add(row)
    await db.commit()


def _attach_visitor_name(
    row: ReviewRequest, visitor_name: str | None
) -> None:
    """Fill a missing recipient name from an optional public-page name field.

    Never overwrites a name already attached by a tracked per-recipient send;
    a public visitor cannot impersonate or rewrite a known contact.
    """
    name = clean_contact_name(visitor_name)
    if name and not row.contact_name:
        row.contact_name = name


async def record_rating(
    db: AsyncSession,
    token: str,
    rating: int,
    visitor_name: str | None = None,
) -> dict | None:
    """Record the selected star rating and return the next-step payload."""
    if rating not in (1, 2, 3, 4, 5):
        raise ValueError("Rating must be between 1 and 5.")
    row = await load_review_request(db, token)
    if row is None:
        return None
    _attach_visitor_name(row, visitor_name)
    channel = await resolve_landing_channel(db, row)
    business_name, location_text, _ = await _location_identity(db, row, channel)
    now = datetime.now(timezone.utc)
    await _upsert_response(
        db,
        row,
        channel,
        rating=rating,
        now=now,
        clear_feedback=rating >= 3,
    )
    if rating <= 2:
        return {
            "mode": "feedback",
            "suggestions": [],
            "google_review_url": None,
        }
    return {
        "mode": "google",
        "suggestions": build_review_suggestions(rating, business_name),
        "google_review_url": google_review_target(
            row, channel, business_name, location_text
        ),
    }


def _clean_feedback_text(message: str) -> str:
    text = _CONTROL_RE.sub("", message or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.strip().split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


async def submit_feedback(
    db: AsyncSession,
    token: str,
    rating: int,
    message: str,
    visitor_name: str | None = None,
) -> bool:
    """Store encrypted private feedback for a 1-2 star response."""
    if rating not in (1, 2):
        raise ValueError("Private feedback requires a 1 or 2 star rating.")
    text = _clean_feedback_text(message)
    if len(text) < MIN_FEEDBACK_CHARS:
        raise ValueError("Add a few words so the team knows what happened.")
    if len(text) > MAX_FEEDBACK_CHARS:
        raise ValueError(f"Feedback is limited to {MAX_FEEDBACK_CHARS} characters.")
    row = await load_review_request(db, token)
    if row is None:
        return False
    _attach_visitor_name(row, visitor_name)
    channel = await resolve_landing_channel(db, row)
    now = datetime.now(timezone.utc)
    await _upsert_response(
        db,
        row,
        channel,
        rating=rating,
        now=now,
        feedback_encrypted=encrypt_message_content(text),
        feedback_submitted_at=now,
    )
    return True


async def prepare_google_redirect(
    db: AsyncSession, token: str
) -> str | None:
    """Return the Google target for a 3-5 star response and record the handoff."""
    row = await load_review_request(db, token)
    if row is None:
        return None
    response = (
        await db.execute(
            select(ReviewResponse).where(
                ReviewResponse.review_request_id == row.id
            )
        )
    ).scalar_one_or_none()
    if response is None or response.rating < 3:
        return None
    channel = await resolve_landing_channel(db, row)
    business_name, location, _ = await _location_identity(db, row, channel)
    target = google_review_target(row, channel, business_name, location)
    if _as_aware(response.google_clicked_at) is None:
        now = datetime.now(timezone.utc)
        response.google_clicked_at = now
        response.updated_at = now
        db.add(response)
        await db.commit()
    return target


async def list_tenant_feedback(
    db: AsyncSession,
    tenant_id: str,
    *,
    rating: int | None = None,
    channel_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """Paginated landing-page responses + tenant-wide rating summary."""
    filters = [ReviewResponse.user_id == tenant_id]
    if rating is not None:
        filters.append(ReviewResponse.rating == rating)
    if channel_id:
        filters.append(ReviewResponse.channel_id == channel_id)

    total = int(
        (
            await db.execute(
                select(func.count()).select_from(ReviewResponse).where(*filters)
            )
        ).scalar()
        or 0
    )
    rows = (
        await db.execute(
            select(
                ReviewResponse,
                ReviewRequest.contact,
                ReviewRequest.contact_name,
                Channel.display_name,
            )
            .outerjoin(
                ReviewRequest,
                ReviewRequest.id == ReviewResponse.review_request_id,
            )
            .outerjoin(Channel, Channel.id == ReviewResponse.channel_id)
            .where(*filters)
            .order_by(
                ReviewResponse.created_at.desc(),
                ReviewResponse.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
    ).all()

    grouped = (
        await db.execute(
            select(ReviewResponse.rating, func.count())
            .where(ReviewResponse.user_id == tenant_id)
            .group_by(ReviewResponse.rating)
        )
    ).all()
    rating_counts = {str(star): 0 for star in range(1, 6)}
    for star, count in grouped:
        if star in range(1, 6):
            rating_counts[str(star)] = int(count or 0)
    total_responses = sum(rating_counts.values())
    weighted = sum(int(star) * count for star, count in rating_counts.items())
    average_rating = (
        round(weighted / total_responses, 2) if total_responses else None
    )
    feedback_count = int(
        (
            await db.execute(
                select(func.count())
                .select_from(ReviewResponse)
                .where(
                    ReviewResponse.user_id == tenant_id,
                    ReviewResponse.feedback_submitted_at.is_not(None),
                )
            )
        ).scalar()
        or 0
    )
    google_click_count = int(
        (
            await db.execute(
                select(func.count())
                .select_from(ReviewResponse)
                .where(
                    ReviewResponse.user_id == tenant_id,
                    ReviewResponse.google_clicked_at.is_not(None),
                )
            )
        ).scalar()
        or 0
    )

    items = [
        {
            "id": response.id,
            "review_request_id": response.review_request_id,
            "rating": response.rating,
            "feedback": (
                decrypt_message_content(response.feedback_encrypted)
                if response.feedback_submitted_at is not None
                else None
            ),
            "contact": contact,
            "contact_name": contact_name,
            "channel_id": response.channel_id,
            "location_name": location_name,
            "created_at": response.created_at,
            "feedback_submitted_at": response.feedback_submitted_at,
            "google_clicked_at": response.google_clicked_at,
        }
        for response, contact, contact_name, location_name in rows
    ]
    return {
        "items": items,
        "total": total,
        "summary": {
            "total_responses": total_responses,
            "feedback_count": feedback_count,
            "google_click_count": google_click_count,
            "average_rating": average_rating,
            "rating_counts": rating_counts,
        },
    }
