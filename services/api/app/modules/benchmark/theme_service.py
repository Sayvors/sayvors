"""Cache-only review sampling and durable benchmark theme analyses."""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..analytics.models import ReviewInsight
from ..channels.models import Channel
from ..jobs.models import Job, JobStatus
from ..jobs.service import submit_job
from ..jobs.types import JobType
from . import compare, limits, service
from .models import BenchmarkThemeAnalysis
from .theme_extraction import THEME_EXTRACTOR_VERSION, extract_local_themes, group_theme_comparison, normalize_theme_key

# Evidence cap shared with the comparison sample. The LLM still sees at most 50
# reviews (theme_jobs), while local extraction can use the whole bounded sample.
MAX_SAMPLE_REVIEWS = limits.MAX_REVIEWS_PER_PLACE
MAX_REVIEW_TEXT = 600
VALID_SENTIMENTS = {"positive", "neutral", "negative"}
RETRY_COOLDOWN_SECONDS = 300
ACTIVE_JOB_STATUSES = {
    JobStatus.accepted.value,
    JobStatus.queued.value,
    JobStatus.running.value,
    JobStatus.retrying.value,
    JobStatus.blocked.value,
}


def _bounded(value: Any, limit: int) -> str | None:
    text = str(value or "").strip()[:limit]
    return text or None


_TRANSLATED_MARKER = re.compile(r"\(\s*translated by google\s*\)", re.IGNORECASE)
_ORIGINAL_MARKER = re.compile(r"\(\s*(?:original|الأصل|الاصل)\s*\)", re.IGNORECASE)
_TRANSLATED_TAIL = re.compile(r"translated by google", re.IGNORECASE)
_ARABIC_TRANSLATED_TAIL = re.compile(r"تمت الترجمة بواسطة\s*google", re.IGNORECASE)


def _clean_review_text(value: Any) -> str:
    """Drop Google translate boilerplate before keyword extraction.

    BOQ/Places review bodies often contain ``(Translated by Google) ...`` and a
    following ``(Original)`` section. Keyword extraction must see the original
    customer words, not the translation chrome — otherwise "translated google"
    becomes a top keyword.
    """
    text = str(value or "")
    original = _ORIGINAL_MARKER.search(text)
    if original is not None and text[original.end():].strip():
        text = text[original.end():]
    text = _TRANSLATED_MARKER.sub("", text)
    text = _TRANSLATED_TAIL.sub("", text)
    text = _ARABIC_TRANSLATED_TAIL.sub("", text)
    return " ".join(text.split())


def _rating(value: Any) -> int | float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= number <= 5:
        return None
    return int(number) if number.is_integer() else number


def _timestamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return parsed.isoformat()
    return _bounded(value, 64)

def _sentiment(stored: Any, rating: int | float | None) -> str:
    value = str(stored or "").lower()
    if value in VALID_SENTIMENTS:
        return value
    if rating is None:
        return "neutral"
    if rating >= 4:
        return "positive"
    if rating == 3:
        return "neutral"
    return "negative"


def normalize_reviews(
    reviews: list[dict[str, Any]], *, limit: int = MAX_SAMPLE_REVIEWS
) -> list[dict[str, Any]]:
    """Bound provider/analytics rows and synthesize stable ids when absent."""
    normalized: list[dict[str, Any]] = []
    duplicate_counts: dict[str, int] = {}
    seen_ids: set[str] = set()
    for raw in reviews:
        if not isinstance(raw, dict):
            continue
        text = _bounded(_clean_review_text(raw.get("text", raw.get("review_text"))), MAX_REVIEW_TEXT)
        if not text:
            continue
        rating = _rating(raw.get("rating"))
        author = _bounded(raw.get("author", raw.get("reviewer_name")), 255)
        photo = _bounded(raw.get("author_photo", raw.get("reviewer_photo_url")), 1024)
        reviewed_at = _timestamp(
            raw.get("reviewed_at", raw.get("publish_time", raw.get("time", raw.get("created_at"))))
        )
        review_url = _bounded(raw.get("review_url", raw.get("url")), 1024)
        review_id = _bounded(raw.get("review_id"), 255)
        if review_id is None:
            identity = json.dumps(
                [text, rating, author, photo, reviewed_at, review_url],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            digest = hashlib.sha256(identity.encode()).hexdigest()[:24]
            occurrence = duplicate_counts.get(digest, 0)
            duplicate_counts[digest] = occurrence + 1
            review_id = f"synthetic:{digest}" + (f":{occurrence}" if occurrence else "")
        if review_id in seen_ids:
            continue
        seen_ids.add(review_id)
        normalized.append({
            "review_id": review_id,
            "review_url": review_url,
            "text": text,
            "rating": rating,
            "sentiment": _sentiment(raw.get("sentiment"), rating),
            "author": author,
            "author_photo": photo,
            "reviewed_at": reviewed_at,
        })
        if len(normalized) >= limit:
            break
    return normalized


def hash_sample(reviews: list[dict[str, Any]]) -> str:
    """Content hash of the exact normalized evidence in newest-first order."""
    canonical = json.dumps(
        {"version": THEME_EXTRACTOR_VERSION, "reviews": reviews},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def _sample_limit(db: AsyncSession) -> tuple[int, int]:
    """Evidence cap and active window for one theme sample.

    The retired full-history mode cannot widen either value: a 22k-review
    listing still contributes the newest 250 reviews inside the admin window.
    """
    config = await service.get_config(db)
    return limits.MAX_REVIEWS_PER_PLACE, limits.review_window_days(config)


async def build_subject_sample(
    db: AsyncSession, tenant_id: str, raw_subject: str
) -> dict[str, Any] | None:
    """Resolve one subject from tenant-scoped caches; never call a provider."""
    try:
        kind, external_id = compare.parse_subject(raw_subject)
    except compare.CompareError:
        return None

    limit, window_days = await _sample_limit(db)

    if kind == "saved":
        saved = await service.get_saved(db, tenant_id, external_id)
        if saved is None:
            return None
        reviews = normalize_reviews(
            compare._reviews_in_window(
                list(saved.reviews or []), window_days, limit=limit
            ),
            limit=limit,
        )
        return {
            "key": str(raw_subject),
            "kind": kind,
            "subject_id": saved.id,
            "name": saved.name or saved.label or saved.place_id,
            "reviews": reviews,
            "sample_hash": hash_sample(reviews),
        }

    channel = (
        await db.execute(
            select(Channel).where(Channel.id == external_id, Channel.user_id == tenant_id)
        )
    ).scalar_one_or_none()
    if channel is None or channel.platform != "google_reviews":
        return None
    cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
    published = func.coalesce(ReviewInsight.review_updated_at, ReviewInsight.created_at).label("published")
    rows = (
        await db.execute(
            select(
                ReviewInsight.review_id,
                ReviewInsight.review_text,
                ReviewInsight.rating,
                ReviewInsight.sentiment,
                ReviewInsight.reviewer_name,
                ReviewInsight.reviewer_photo_url,
                ReviewInsight.review_url,
                published,
            ).where(
                ReviewInsight.user_id == tenant_id,
                ReviewInsight.channel_id == external_id,
                ReviewInsight.removed_at.is_(None),
                published >= cutoff,
            ).order_by(published.desc(), ReviewInsight.id.desc()).limit(limit)
        )
    ).all()
    reviews = normalize_reviews([
        {
            "review_id": row.review_id,
            "text": row.review_text,
            "rating": row.rating,
            "sentiment": row.sentiment,
            "author": row.reviewer_name,
            "author_photo": row.reviewer_photo_url,
            "review_url": row.review_url,
            "reviewed_at": row.published,
        }
        for row in rows
    ], limit=limit)
    return {
        "key": str(raw_subject),
        "kind": kind,
        "subject_id": channel.id,
        "name": channel.display_name or channel.id,
        "reviews": reviews,
        "sample_hash": hash_sample(reviews),
    }


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _analysis_for_update(
    db: AsyncSession, tenant_id: str, subject_type: str, subject_id: str
) -> BenchmarkThemeAnalysis | None:
    return (
        await db.execute(
            select(BenchmarkThemeAnalysis)
            .where(
                BenchmarkThemeAnalysis.tenant_id == tenant_id,
                BenchmarkThemeAnalysis.subject_type == subject_type,
                BenchmarkThemeAnalysis.subject_id == subject_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def ensure_theme_analysis(
    db: AsyncSession,
    tenant_id: str,
    raw_subject: str,
    *,
    retry: bool = False,
    sample: dict[str, Any] | None = None,
) -> BenchmarkThemeAnalysis | None:
    """Atomically ensure one analysis row and its durable bulk job.

    The unique subject row is the concurrency boundary. A savepoint absorbs a
    concurrent insert conflict, then the winner is locked and re-evaluated.
    Retry keys include the previous job id (the retry generation), so a dead
    job is never returned by ``submit_job`` idempotency.
    """
    sample = sample or await build_subject_sample(db, tenant_id, raw_subject)
    if sample is None:
        await db.commit()
        return None

    analysis = await _analysis_for_update(
        db, tenant_id, sample["kind"], sample["subject_id"]
    )
    is_new = analysis is None
    if analysis is None:
        try:
            async with db.begin_nested():
                analysis = BenchmarkThemeAnalysis(
                    tenant_id=tenant_id,
                    subject_type=sample["kind"],
                    subject_id=sample["subject_id"],
                    sample_hash=sample["sample_hash"],
                    sample_json=sample["reviews"],
                    status="pending",
                )
                db.add(analysis)
                await db.flush()
        except IntegrityError:
            analysis = await _analysis_for_update(
                db, tenant_id, sample["kind"], sample["subject_id"]
            )
            if analysis is None:
                raise
            is_new = False

    same_hash = analysis.sample_hash == sample["sample_hash"]
    if same_hash and analysis.status == "ready":
        await db.commit()
        return analysis

    if same_hash and analysis.status in {"pending", "running"}:
        job = await db.get(Job, analysis.job_id) if analysis.job_id else None
        if job is not None and job.tenant_id == tenant_id and job.status in ACTIVE_JOB_STATUSES:
            await db.commit()
            return analysis

    # A normal GET reports a terminal error; only the explicit retry endpoint
    # re-runs it. Stale ready samples rebuild immediately on the next GET so a
    # deployed extractor-version change cannot leave noisy cached themes.
    if analysis.status == "failed" and not retry:
        await db.commit()
        return analysis

    if not is_new and same_hash and analysis.status != "ready":
        updated_at = _aware(analysis.updated_at)
        age = (datetime.now(timezone.utc) - updated_at).total_seconds()
        if age < RETRY_COOLDOWN_SECONDS:
            await db.commit()
            return analysis

    previous_job_id = analysis.job_id or "initial"
    analysis.sample_hash = sample["sample_hash"]
    analysis.sample_json = sample["reviews"]
    analysis.themes = []
    analysis.status = "pending"
    analysis.source = None
    analysis.model = None
    analysis.error = None
    analysis.updated_at = datetime.now(timezone.utc)
    job = await submit_job(
        db,
        tenant_id=tenant_id,
        job_type=JobType.benchmark_theme_extract.value,
        payload={
            "analysis_id": analysis.id,
            "subject_type": analysis.subject_type,
            "subject_id": analysis.subject_id,
            "sample_hash": analysis.sample_hash,
        },
        idempotency_key=(
            f"benchmark.theme_extract:{analysis.id}:"
            f"{previous_job_id}:{analysis.sample_hash}"
        ),
        subject_type="benchmark_theme_analysis",
        subject_id=analysis.id,
        lane_key=f"benchmark-theme:{analysis.id}",
    )
    analysis.job_id = job.id
    await db.commit()
    return analysis


def _surface_token(value: str) -> str:
    normalized = normalize_theme_key(value)
    if len(normalized) > 3 and normalized.startswith("ال"):
        normalized = normalized[2:]
    return normalized


def _verbatim_quote(text: str, label: str) -> str:
    """Recover an exact source span for the theme, never generate prose."""
    if not text:
        return ""
    direct = text.casefold().find(label.casefold())
    if direct >= 0:
        return text[direct : direct + len(label)]

    tokens = list(re.finditer(r"[^\W_]+", text, flags=re.UNICODE))
    label_tokens = [_surface_token(token) for token in re.findall(r"[^\W_]+", label, flags=re.UNICODE)]
    label_tokens = [token for token in label_tokens if token]
    if label_tokens:
        width = len(label_tokens)
        for start in range(len(tokens) - width + 1):
            window = tokens[start : start + width]
            candidate = [_surface_token(match.group()) for match in window]
            if candidate == label_tokens or sorted(candidate) == sorted(label_tokens):
                return text[window[0].start() : window[-1].end()]
        for match in tokens:
            if _surface_token(match.group()) in label_tokens:
                return match.group()
    return text


def _row_sentiment(cells: dict[str, dict[str, Any]]) -> str | None:
    mentions = sum(int(cell.get("mentions") or 0) for cell in cells.values())
    positive = sum(int(cell.get("positive") or 0) for cell in cells.values())
    negative = sum(int(cell.get("negative") or 0) for cell in cells.values())
    if mentions <= 0:
        return None
    if positive + negative == 0:
        return "neutral"
    if (
        positive > 0
        and negative > 0
        and positive / mentions < 0.6
        and negative / mentions < 0.6
    ):
        return "mixed"
    return "positive" if positive >= negative else "negative"


def _quote(theme: dict[str, Any], example: dict[str, Any], review: dict[str, Any] | None) -> dict[str, Any]:
    source = review or example
    text = str(source.get("text") or "")[:MAX_REVIEW_TEXT]
    return {
        "review_id": source.get("review_id"),
        "quote": _verbatim_quote(text, str(theme.get("label") or "")),
        "review_text": text,
        "rating": source.get("rating"),
        "author": source.get("author"),
        "author_photo": source.get("author_photo"),
        "reviewed_at": source.get("reviewed_at", source.get("time")),
        "review_url": source.get("review_url"),
    }


def _cell(theme: dict[str, Any], reviews: dict[str, dict[str, Any]]) -> dict[str, Any]:
    quotes = []
    for example in (theme.get("examples") or [])[:2]:
        if not isinstance(example, dict):
            continue
        review = reviews.get(str(example.get("review_id") or ""))
        quote = _quote(theme, example, review)
        if quote["review_text"]:
            quotes.append(quote)
    return {
        "mentions": int(theme.get("mentions") or 0),
        "sample_size": int(theme.get("sample_size") or 0),
        "percentage": theme.get("pct", 0.0),
        "positive": int(theme.get("positive_mentions") or 0),
        "neutral": int(theme.get("neutral_mentions") or 0),
        "negative": int(theme.get("negative_mentions") or 0),
        "quotes": quotes,
    }


def _name_terms(name: str | None) -> set[str]:
    """Normalized tokens of a business name, used to reject brand-only themes."""
    return {
        token
        for token in normalize_theme_key(name or "").split()
        if len(token) > 1
    }


def _is_name_theme(theme: dict[str, Any], name: str | None) -> bool:
    """True when every token in a theme is part of the business name."""
    theme_tokens = set(
        normalize_theme_key(theme.get("normalized") or theme.get("label") or "").split()
    )
    name_tokens = _name_terms(name)
    return bool(theme_tokens and name_tokens and theme_tokens <= name_tokens)


def assemble_theme_response(
    records: list[dict[str, Any]],
    *,
    own_key: str | None = None,
) -> dict[str, Any]:
    """Map persisted themes through the shared grouper into the API contract."""
    subjects = []
    ready = []
    for record in records:
        subject = {
            key: record.get(key)
            for key in (
                "key", "name", "kind", "status", "sample_size", "sample_hash",
                "analyzed_at", "source", "error_code", "error_message",
                "retry_after_seconds",
            )
        }
        subjects.append(subject)
        if record.get("status") == "ready" or (
            record.get("status") == "pending" and record.get("themes")
        ):
            themes = [
                theme
                for theme in (record.get("themes") or [])
                if not _is_name_theme(theme, record.get("name"))
            ]
            ready.append({"key": record["key"], "themes": themes})

    own_key = own_key or next(
        (record["key"] for record in records if record.get("kind") == "own"), None
    )
    records_by_key = {record["key"]: record for record in records}
    rows = []
    for grouped in group_theme_comparison(ready, own_key=own_key):
        cells = {
            key: _cell(theme, {
                str(review.get("review_id") or ""): review
                for review in records_by_key[key]["reviews"]
            })
            for key, theme in grouped["cells"].items()
        }
        sentiment = _row_sentiment(cells)
        if sentiment is None:
            continue
        rows.append({
            "key": grouped["key"],
            "label": grouped["label"],
            "sentiment": sentiment,
            "cells": cells,
            "own_pct": grouped["own_pct"],
            "peer_median_pct": grouped["peer_median_pct"],
            "gap_pct": grouped["gap_pct"],
            "max_mentions": grouped["max_mentions"],
        })
    return {"subjects": subjects, "rows": rows}


async def theme_response(
    db: AsyncSession,
    tenant_id: str,
    raw_subjects: list[str],
    *,
    retry: bool = False,
    main_key: str | None = None,
) -> dict[str, Any]:
    """Read/enqueue up to six subjects and assemble only persisted results."""
    if not 1 <= len(raw_subjects) <= compare.MAX_SUBJECTS:
        raise compare.CompareError(f"Ask for themes of one to {compare.MAX_SUBJECTS} subjects.")
    records = []
    for raw in raw_subjects:
        key = str(raw)
        sample = await build_subject_sample(db, tenant_id, key)
        if sample is None:
            try:
                kind, _ident = compare.parse_subject(key)
            except compare.CompareError:
                kind = "unknown"
            records.append({
                "key": key,
                "name": key,
                "kind": kind,
                "status": "unavailable",
                "sample_size": 0,
                "sample_hash": None,
                "analyzed_at": None,
                "retry_after_seconds": 0,
                "error_code": "unavailable",
                "error_message": "This subject is not available in your workspace.",
                "reviews": [],
                "themes": [],
            })
            continue

        analysis = await ensure_theme_analysis(
            db, tenant_id, key, retry=retry, sample=sample
        )
        # Re-read under the same row lock the worker uses before adding instant
        # local evidence. A worker that finished while ensure_theme_analysis
        # returned must not have its LLM themes overwritten by the fallback.
        analysis = await _analysis_for_update(
            db, tenant_id, analysis.subject_type, analysis.subject_id
        ) or analysis
        status = {"pending": "pending", "running": "pending", "ready": "ready", "failed": "error"}.get(
            analysis.status, "error"
        )
        if status == "pending" and not analysis.themes:
            # Local extraction is deterministic and fast (~30ms for 50 reviews).
            # Show useful evidence immediately while the LLM refinement runs in
            # the background; the worker replaces these themes when it finishes.
            analysis.themes = extract_local_themes(
                analysis.sample_json or [],
                exclude_terms=_name_terms(sample["name"]),
            )
            analysis.source = "local"
            analysis.updated_at = datetime.now(timezone.utc)
            await db.commit()
        retry_after_seconds = 0
        if status == "error":
            age = (datetime.now(timezone.utc) - _aware(analysis.updated_at)).total_seconds()
            retry_after_seconds = max(0, math.ceil(RETRY_COOLDOWN_SECONDS - age))
        record = {
            "key": key,
            "name": sample["name"],
            "kind": sample["kind"],
            "status": status,
            "sample_size": len(analysis.sample_json or []),
            "sample_hash": analysis.sample_hash,
            "analyzed_at": _aware(analysis.updated_at).isoformat() if status in {"ready", "error"} else None,
            "retry_after_seconds": retry_after_seconds,
            "reviews": analysis.sample_json or [],
            "themes": analysis.themes or [],
        }
        if status == "ready":
            record["source"] = analysis.source
        elif status == "error":
            record["error_code"] = "analysis_failed"
            record["error_message"] = analysis.error or "Theme analysis failed."
        records.append(record)
    config = await service.get_config(db)
    window = limits.review_window_days(config)
    return {
        **assemble_theme_response(records, own_key=main_key),
        "window_days": window,
        "window_label": limits.window_label(window),
    }
