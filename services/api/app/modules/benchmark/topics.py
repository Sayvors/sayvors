"""Google's own review topics, recounted inside the admin review window.

Google Maps exposes topic chips on its public place payload, but those counts
are lifetime totals. The benchmark page must still describe the same selected
window as every other metric, so this module uses Google's topic names and
applies them to the reviews Sayvors already holds for the window.

This deliberately does not scrape one page per topic: ten topics would multiply
the request count and the chance of Google blocking the server. The cached
place payload gives the topic vocabulary in one request; the window reviews are
already cached or stored locally.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..channels.models import Channel
from ..redis.service import cache_get, cache_set
from . import compare, limits, placedetail, service
from .models import BenchmarkPlace

logger = logging.getLogger(__name__)

MAX_TOPICS = 12
TOPIC_CACHE_TTL_SECONDS = 24 * 60 * 60
# Google intermittently omits the topic block while still returning a valid
# place payload. A fresh session usually gets it, so retry a few times before
# treating the place as having no topics.
TOPIC_FETCH_ATTEMPTS = 3
_REVIEW_SENTIMENTS = {"positive", "neutral", "negative"}

# Arabic alternates that Google topic chips and review text commonly mix.
_ARABIC_NORMALS = {
    "أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه",
    "ؤ": "و", "ئ": "ي",
}

# Bilingual hints for common Google Maps topic keywords. Keys and values are
# normalized (post-_normalize_token) so matching is cheap and local.
_TOPIC_SYNONYMS: dict[str, set[str]] = {
    "shawarma": {"شاورما", "شاورمه"},
    "beef": {"لحم", "لحمه", "بقري"},
    "chicken": {"دجاج", "فراخ"},
    "broasted": {"بروستد", "بروست"},
    "grill": {"مشويات", "مشوي", "شوايه", "grills"},
    "grills": {"مشويات", "مشوي", "شوايه", "grill"},
    "kibbeh": {"كبه", "كبيبه"},
    "falafel": {"فلافل", "طعميه"},
    "crowded": {"زحمه", "مزدحم", "ازدحام"},
    "parking": {"مواقف", "موقف", "باركنج"},
    "service": {"خدمه"},
    "staff": {"موظفين", "موظف", "عاملين"},
    "price": {"سعر", "اسعار", "prices"},
    "prices": {"سعر", "اسعار", "price"},
    "clean": {"نظيف", "نظافه", "cleanliness"},
    "cleanliness": {"نظيف", "نظافه", "clean"},
    "seating": {"جلوس", "جلسات", "قعدات"},
    "outdoor": {"خارجي", "خارجيه", "outdoors"},
    "family": {"عائلي", "عائلات", "عائله"},
    "variety": {"تنوع", "متنوع"},
    "menu": {"منيو", "قائمه"},
    "burger": {"برجر", "برغر"},
    "pizza": {"بيتزا"},
    "coffee": {"قهوه"},
    "tea": {"شاي"},
    "juice": {"عصير", "عصائر"},
    "dessert": {"حلويات", "حلى"},
    "breakfast": {"فطور", "افطار"},
    "delivery": {"توصيل", "دليفري"},
    "atmosphere": {"اجواء", "جو", "ambiance"},
    "ambiance": {"اجواء", "جو", "atmosphere"},
    "waiting": {"انتظار", "wait"},
    "wait": {"انتظار", "waiting"},
    "portion": {"حجم", "كميه", "portions"},
    "portions": {"حجم", "كميه", "portion"},
    "fresh": {"طازج", "طازجه"},
    "taste": {"طعم", "مذاق", "flavor"},
    "flavor": {"طعم", "نكهه", "taste"},
    "quality": {"جوده"},
    "rice": {"رز", "ارز"},
    "meat": {"لحم", "لحوم"},
    "sandwich": {"ساندويش", "ساندوتش", "sandwiches"},
    "sandwiches": {"ساندويش", "ساندوتش", "sandwich"},
    "hummus": {"حمص"},
    "salad": {"سلطه"},
    "arabic": {"عربي", "عربيه"},
    "section": {"قسم", "اقسام"},
    "area": {"منطقه", "قسم"},
    "items": {"اصناف", "عناصر", "اغراض"},
    "item": {"صنف", "عنصر"},
    "music": {"موسيقي", "اغاني"},
    "view": {"اطلاله", "منظر"},
    "kids": {"اطفال"},
    "children": {"اطفال"},
    "pie": {"فطيره", "فطاير", "pies"},
    "pies": {"فطيره", "فطاير", "pie"},
    "cheese": {"جبن", "جبنه"},
    "juice": {"عصير", "عصائر", "juices"},
    "juices": {"عصير", "عصائر", "juice"},
    "shish": {"شيش", "شيش طاووق"},
    "tawook": {"طاووق", "طاوق"},
    "taouk": {"طاووق", "طاوق"},
    "kebab": {"كباب"},
    "kabob": {"كباب"},
    "lamb": {"لحم", "خروف", "غنم"},
    "fries": {"بطاطس", "فرايز"},
    "potato": {"بطاطس"},
    "baked": {"مخبوز", "مشوي"},
    "bread": {"خبز"},
    "sauce": {"صوص", "صلصه"},
    "garlic": {"ثوم"},
    "spicy": {"حار", "سبايسي"},
    "crispy": {"مقرمش"},
    "portion": {"حجم", "كميه", "portions", "حصه"},
    "portions": {"حجم", "كميه", "portion", "حصه"},
}

# Dynamic synonyms filled by LLM gateway (cached). Key: normalized keyword.
_DYNAMIC_SYNONYMS: dict[str, set[str]] = {}
_DYNAMIC_SYNONYMS_LOCK = __import__("threading").Lock()
_LLM_SYNONYM_CACHE_TTL = 7 * 24 * 60 * 60
# Keywords per LLM call: keeps the JSON answer inside max_tokens.
_SYNONYM_BATCH = 5

# Arabic display labels from the LLM, cached per keyword. Display only: the
# English keyword stays the canonical key for matching, counting and storage.
# 30 days because a topic name's translation never changes.
_ARABIC_LABEL_CACHE_TTL = 30 * 24 * 60 * 60
# Keywords per LLM call: keeps the JSON answer inside max_tokens.
_ARABIC_LABEL_BATCH = 15


async def translate_topic_keywords_with_llm(
    db, tenant_id: str, keywords: list[str]
) -> dict[str, str]:
    """English topic keyword -> short Arabic label, cached per keyword.

    Google supplies English topic names; Arabic-interface users need a gloss.
    One batched LLM call fills the misses, each answer cached in Redis for 30
    days, so a topic is translated once and then free. Failures return partial
    results (or {}) and never break the page.
    """
    from ..llm.gateway import LLMMessage, complete, resolve_tenant_model

    cleaned: list[str] = []
    seen: set[str] = set()
    for kw in keywords[:_ARABIC_LABEL_BATCH * 2]:
        k = str(kw or "").strip()
        nk = _normalize(k)
        if not k or not nk or nk in seen:
            continue
        seen.add(nk)
        cleaned.append(k)
    if not cleaned:
        return {}

    out: dict[str, str] = {}
    missing: list[str] = []
    for kw in cleaned:
        norm = _normalize(kw)
        try:
            cached = await cache_get(f"bm:topic-ar:{norm}")
            if cached:
                out[kw] = str(cached)
                continue
            # A recent failure backs off instead of hammering the provider.
            if await cache_get(f"bm:topic-ar:fail:{norm}"):
                continue
        except Exception:
            pass
        missing.append(kw)

    if not missing:
        return out

    try:
        model = await resolve_tenant_model(db)
    except Exception as exc:
        logger.warning("Topic Arabic model resolution failed: %s", exc)
        return out

    # Chunked like the synonyms: a long answer would otherwise be truncated
    # into invalid JSON and every keyword in the call would be lost.
    for start in range(0, len(missing), _ARABIC_LABEL_BATCH):
        chunk = missing[start : start + _ARABIC_LABEL_BATCH]
        prompt = (
            "Return JSON only: an object mapping each English Google-review topic "
            "keyword to a short natural Arabic label (1-4 words). Keep brand names "
            "in Latin script. No explanations.\nKeywords: "
            + json.dumps(chunk, ensure_ascii=False)
        )
        try:
            resp = await asyncio.wait_for(
                complete(
                    model=model,
                    messages=[LLMMessage(role="user", content=prompt)],
                    system_prompt="You return strict JSON: {\"English keyword\":\"Arabic label\"}",
                    temperature=0.1,
                    max_tokens=500,
                    tenant_id=tenant_id,
                    purpose="benchmark.topic_arabic",
                ),
                timeout=8.0,
            )
            text = (resp.content or "").strip()
            if text.startswith("```"):
                text = text.strip("`")
                if text.lower().startswith("json"):
                    text = text[4:].strip()
            data = json.loads(text)
        except Exception as exc:
            logger.warning(
                "Topic Arabic translation failed for %d keyword(s): %s", len(chunk), exc
            )
            # Back off 10 minutes, then retry on the next run.
            for kw in chunk:
                try:
                    await cache_set(f"bm:topic-ar:fail:{_normalize(kw)}", "1", 600)
                except Exception:
                    pass
            continue
        if not isinstance(data, dict):
            continue
        for kw in chunk:
            label = data.get(kw) or data.get(_normalize(kw)) or ""
            label = str(label).strip()[:80]
            if not label:
                continue
            out[kw] = label
            try:
                await cache_set(
                    f"bm:topic-ar:{_normalize(kw)}",
                    label,
                    _ARABIC_LABEL_CACHE_TTL,
                )
            except Exception:
                pass

    return out


# Bounded warmer: per run, at most this many places and keywords are scanned.
_WARM_PLACES = 200
_WARM_KEYWORDS = 60


async def warm_topic_arabic_labels(
    db: AsyncSession, *, limit_keywords: int = _WARM_KEYWORDS
) -> dict[str, int]:
    """Translate missing Arabic labels in the background, billed per tenant.

    The due set is derived (stored topics + focused keywords), so there is no
    queue to lose: a keyword is due exactly while it is rendered somewhere and
    absent from the cache. Failures are negative-cached by the translate call
    and retried on the next run. Returns counts for the worker log/metrics.
    """
    from .models import BenchmarkPlace, FocusedKeyword

    by_tenant: dict[str, set[str]] = {}

    places = (
        await db.execute(
            select(BenchmarkPlace)
            .order_by(BenchmarkPlace.updated_at.desc())
            .limit(_WARM_PLACES)
        )
    ).scalars().all()
    for place in places:
        tid = str(place.tenant_id or "")
        if not tid:
            continue
        for topic in place.review_topics or []:
            if not isinstance(topic, dict):
                continue
            kw = str(topic.get("keyword") or "").strip()
            if kw:
                by_tenant.setdefault(tid, set()).add(kw)

    for row in (
        await db.execute(
            select(FocusedKeyword)
            .order_by(FocusedKeyword.created_at.desc())
            .limit(_WARM_PLACES)
        )
    ).scalars():
        tid = str(row.tenant_id or "")
        kw = str(row.keyword or "").strip()
        if tid and kw:
            by_tenant.setdefault(tid, set()).add(kw)

    translated = 0
    tenants = 0
    budget = max(1, int(limit_keywords))
    for tenant_id, keywords in by_tenant.items():
        if budget <= 0:
            break
        batch = sorted(keywords)[:budget]
        budget -= len(batch)
        tenants += 1
        labels = await translate_topic_keywords_with_llm(db, tenant_id, batch)
        translated += len(labels)
    return {"tenants": tenants, "translated": translated}


async def run_topic_label_worker() -> None:
    """Hourly warmer for Arabic topic labels (bounded, per-tenant billing)."""
    from ...database import async_session

    interval_seconds = 60 * 60
    while True:
        try:
            async with async_session() as db:
                result = await warm_topic_arabic_labels(db)
            if result.get("translated"):
                logger.info("Arabic topic labels warmed: %s", result)
        except Exception:
            logger.exception("Arabic topic label worker failed")
        await asyncio.sleep(interval_seconds)


def _merge_dynamic_synonyms(keyword: str, synonyms: list[str]) -> None:
    norm_key = _normalize(keyword)
    values = {_normalize_token(s) for s in synonyms if isinstance(s, str)}
    values = {v for v in values if len(v) > 1}
    if not norm_key or not values:
        return
    with _DYNAMIC_SYNONYMS_LOCK:
        bucket = _DYNAMIC_SYNONYMS.setdefault(norm_key, set())
        bucket.update(values)


async def expand_topic_keywords_with_llm(
    db, tenant_id: str, keywords: list[str]
) -> dict[str, list[str]]:
    """Translate/expand topic keywords into short bilingual match terms.

    One small LLM call for a batch, cached per keyword in Redis for 7 days.
    """
    from ..llm.gateway import LLMMessage, complete, resolve_tenant_model

    cleaned = []
    seen: set[str] = set()
    for kw in keywords[:MAX_TOPICS]:
        k = str(kw or "").strip()
        nk = _normalize(k)
        if not k or not nk or nk in seen:
            continue
        seen.add(nk)
        cleaned.append(k)
    if not cleaned:
        return {}

    # Serve from Redis cache first.
    out: dict[str, list[str]] = {}
    missing: list[str] = []
    for kw in cleaned:
        key = f"bm:topic-syn:{_normalize(kw)}"
        try:
            cached = await cache_get(key)
            if cached:
                vals = json.loads(cached)
                if isinstance(vals, list):
                    out[kw] = [str(v) for v in vals if isinstance(v, str)]
                    _merge_dynamic_synonyms(kw, out[kw])
                    continue
        except Exception:
            pass
        missing.append(kw)

    if not missing:
        return out

    # Small chunks: a 12-keyword answer with 5 synonyms each overruns a small
    # token budget and comes back as truncated (unterminated) JSON. One bad
    # chunk then only loses its own keywords, and max_tokens has headroom.
    model = None
    try:
        model = await resolve_tenant_model(db)
    except Exception as exc:
        logger.warning("Topic synonym model resolution failed: %s", exc)
        return out

    for start in range(0, len(missing), _SYNONYM_BATCH):
        chunk = missing[start : start + _SYNONYM_BATCH]
        prompt = (
            "Return JSON only. For each Google review topic keyword, give 2-4 short "
            "Arabic or English words/phrases that appear in reviews about that topic. "
            "No explanations.\nKeywords: " + json.dumps(chunk, ensure_ascii=False)
        )
        try:
            resp = await asyncio.wait_for(
                complete(
                    model=model,
                    messages=[LLMMessage(role="user", content=prompt)],
                    system_prompt="You return strict JSON: {\"keyword\":[\"synonym\",...]}",
                    temperature=0.1,
                    max_tokens=500,
                    tenant_id=tenant_id,
                    purpose="benchmark.topic_synonyms",
                ),
                timeout=8.0,
            )
            text = (resp.content or "").strip()
            # be tolerant of fenced json
            if text.startswith("```"):
                text = text.strip("`")
                if text.lower().startswith("json"):
                    text = text[4:].strip()
            data = json.loads(text)
        except Exception as exc:
            logger.warning("Topic synonym expansion failed for %d keyword(s): %s", len(chunk), exc)
            continue
        if not isinstance(data, dict):
            continue
        for kw in chunk:
            vals = data.get(kw) or data.get(_normalize(kw)) or []
            if not isinstance(vals, list):
                continue
            clean_vals = [str(v).strip()[:40] for v in vals if str(v).strip()][:6]
            if not clean_vals:
                continue
            out[kw] = clean_vals
            _merge_dynamic_synonyms(kw, clean_vals)
            try:
                await cache_set(
                    f"bm:topic-syn:{_normalize(kw)}",
                    json.dumps(clean_vals, ensure_ascii=False),
                    _LLM_SYNONYM_CACHE_TTL,
                )
            except Exception:
                pass

    return out


async def load_cached_topic_synonyms(keywords: list[str]) -> None:
    """Warm the in-memory synonym cache from Redis (no LLM call)."""
    for kw in keywords[:MAX_TOPICS]:
        nk = _normalize(kw)
        if not nk:
            continue
        with _DYNAMIC_SYNONYMS_LOCK:
            if nk in _DYNAMIC_SYNONYMS:
                continue
        try:
            cached = await cache_get(f"bm:topic-syn:{nk}")
            if cached:
                vals = json.loads(cached)
                if isinstance(vals, list):
                    _merge_dynamic_synonyms(kw, vals)
        except Exception:
            pass


def _strip_arabic_marks(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", value)
    for source, target in _ARABIC_NORMALS.items():
        value = value.replace(source, target)
    return value


def _normalize(value: Any) -> str:
    return " ".join(_strip_arabic_marks(value).lower().split())


def _normalize_token(value: str) -> str:
    token = _strip_arabic_marks(value)
    if len(token) > 3 and token.startswith("ال"):
        token = token[2:]
    return token


def _tokens(value: Any) -> set[str]:
    return {
        token
        for token in (
            _normalize_token(raw)
            for raw in re.findall(r"[^\W_]+", _normalize(value), flags=re.UNICODE)
        )
        if len(token) > 1
    }


def _topic_groups(keyword: str) -> list[set[str]]:
    """Return one synonym group per meaningful keyword token.

    A review matches when every group has at least one representative in the
    review. Groups include bilingual synonyms so English Google topic names can
    match Arabic reviews.
    """
    groups: list[set[str]] = []
    for raw in re.findall(r"[^\W_]+", _normalize(keyword), flags=re.UNICODE):
        token = _normalize_token(raw)
        if len(token) <= 1:
            continue
        group = {token}
        for alt in _TOPIC_SYNONYMS.get(token, ()):  # normalized keys
            norm_alt = _normalize_token(alt)
            if len(norm_alt) > 1:
                group.add(norm_alt)
        groups.append(group)
    return groups


# Backward-compatible name used by topic_sentiment worker.
def _topic_tokens(keyword: str) -> list[set[str]]:
    return _topic_groups(keyword)


def _review_text(review: dict[str, Any]) -> str:
    return str(review.get("text") or review.get("review_text") or "")


def _review_matches(topic_groups: list[set[str]], review: dict[str, Any], keyword: str = "") -> bool:
    if not topic_groups:
        return False
    text = _review_text(review)
    haystack = _tokens(text)
    norm_text = _normalize(text)

    # Dynamic LLM-expanded whole-keyword synonyms (cached).
    if keyword:
        nk = _normalize(keyword)
        with _DYNAMIC_SYNONYMS_LOCK:
            dyn = set(_DYNAMIC_SYNONYMS.get(nk, ()))
        if dyn and any((m in haystack) or (len(m) > 2 and m in norm_text) for m in dyn):
            return True

    hits = 0
    for group in topic_groups:
        if haystack.intersection(group):
            hits += 1
            continue
        # Fallback: substring for multi-char tokens that tokenization splits oddly.
        if any(len(member) > 2 and member in norm_text for member in group):
            hits += 1
    # Require at least one group, and all groups for single-group topics;
    # for multi-group topics allow a strong partial match (>= half).
    needed = 1 if len(topic_groups) == 1 else max(1, (len(topic_groups) + 1) // 2)
    return hits >= needed


def _review_sentiment(review: dict[str, Any]) -> str:
    stored = str(review.get("sentiment") or "").lower()
    if stored in _REVIEW_SENTIMENTS:
        return stored
    try:
        rating = int(review.get("rating"))
    except (TypeError, ValueError):
        return "neutral"
    if rating >= 4:
        return "positive"
    if rating <= 2:
        return "negative"
    return "neutral"


def _recount(topics: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only Google topics that occur in the bounded window sample.

    If topics were already classified by the sentiment worker (``classified``
    marker), return them as-is: recomputing with rating-based sentiment would
    discard the model's per-review classification.
    """
    if topics and all(isinstance(t, dict) and t.get("classified") == "model" for t in topics):
        ready = []
        for topic in topics[:MAX_TOPICS]:
            keyword = str(topic.get("keyword") or "").strip()
            topic_id = str(topic.get("id") or "").strip()
            total = int(topic.get("total") or 0)
            if not keyword or not topic_id or total <= 0:
                continue
            ready.append({
                "id": topic_id,
                "keyword": keyword,
                "total": total,
                "positive": int(topic.get("positive") or 0),
                "neutral": int(topic.get("neutral") or 0),
                "negative": int(topic.get("negative") or 0),
                "classified": "model",
            })
        return sorted(ready, key=lambda item: (-int(item["total"]), item["keyword"].casefold()))

    counted: list[dict[str, Any]] = []
    for topic in topics[:MAX_TOPICS]:
        keyword = str(topic.get("keyword") or "").strip()
        topic_id = str(topic.get("id") or "").strip()
        tokens = _topic_tokens(keyword)
        if not keyword or not topic_id or not tokens:
            continue

        positive = neutral = negative = 0
        for review in reviews:
            if not isinstance(review, dict) or not _review_matches(tokens, review, keyword):
                continue
            sentiment = _review_sentiment(review)
            if sentiment == "positive":
                positive += 1
            elif sentiment == "negative":
                negative += 1
            else:
                neutral += 1

        total = positive + neutral + negative
        if total <= 0:
            continue
        counted.append({
            "id": topic_id,
            "keyword": keyword,
            "total": total,
            "positive": positive,
            "neutral": neutral,
            "negative": negative,
        })
    return sorted(counted, key=lambda item: (-int(item["total"]), item["keyword"].casefold()))


async def _cached_topic_names(feature_id: str) -> list[dict[str, Any]]:
    """Fetch/cache Google's lifetime topic chips for one Maps feature id."""
    key = f"bm:topics:{feature_id}"
    try:
        cached = await cache_get(key)
        if cached:
            parsed = json.loads(cached)
            if isinstance(parsed, list):
                items = [item for item in parsed if isinstance(item, dict)]
                # Never serve a cached empty list: Google can transiently return
                # no topics (blocked/consent page), and caching that for 24h
                # strands the place in "topic sentiment pending" forever.
                if items:
                    return items
    except Exception:
        logger.warning("Benchmark topic cache read failed", exc_info=True)

    normalized: list[dict[str, Any]] = []
    for attempt in range(TOPIC_FETCH_ATTEMPTS):
        details = await placedetail.get_place(feature_id)
        topics = details.get("review_topics") or []
        normalized = [
            {
                "id": str(item.get("id") or "")[:64],
                "keyword": str(item.get("keyword") or "")[:120],
                "total": int(item.get("total") or 0),
                "positive": int(item.get("positive") or 0),
                "neutral": int(item.get("neutral") or 0),
                "negative": int(item.get("negative") or 0),
            }
            for item in topics
            if isinstance(item, dict) and item.get("id") and item.get("keyword")
        ]
        if normalized:
            break
        if attempt + 1 < TOPIC_FETCH_ATTEMPTS:
            # A fresh session is used on the next attempt; a short backoff
            # avoids hammering Google when it is genuinely refusing.
            await asyncio.sleep(0.4 * (attempt + 1))
    if normalized:
        try:
            await cache_set(key, json.dumps(normalized, ensure_ascii=False), TOPIC_CACHE_TTL_SECONDS)
        except Exception:
            logger.warning("Benchmark topic cache write failed", exc_info=True)
    return normalized


def _saved_topics(saved: BenchmarkPlace) -> list[dict[str, Any]]:
    topics = saved.review_topics or []
    return [item for item in topics if isinstance(item, dict)]


def _own_maps_url(channel: Channel) -> str | None:
    try:
        meta = json.loads(channel.metadata_json or "{}")
    except (TypeError, ValueError):
        return None
    value = meta.get("maps_url") or meta.get("mapsUrl")
    return str(value).strip() if value else None


async def _subject_topics(
    db: AsyncSession, tenant_id: str, raw_subject: str, *, window_days: int,
) -> dict[str, Any]:
    kind, ident = compare.parse_subject(raw_subject)
    if kind == "saved":
        saved = await service.get_saved(db, tenant_id, ident)
        if saved is None:
            return {
                "key": str(raw_subject), "name": None, "kind": kind,
                "status": "unavailable", "sample_size": 0, "topics": [],
                "topics_ready": False, "error_code": "not_found",
            }
        reviews = compare._reviews_in_window(
            list(saved.reviews or []), window_days,
        )
        raw_topics = _saved_topics(saved)
        topics = raw_topics
        if not topics:
            feature = compare.boq.feature_id(saved.maps_url)
            if feature:
                try:
                    topics = await _cached_topic_names(feature)
                except Exception as exc:
                    logger.warning("Google review topics failed for %s: %s", feature, exc)
                    topics = []
        classified = bool(raw_topics) and any(
            isinstance(t, dict) and t.get("classified") == "model" for t in raw_topics
        )
        await load_cached_topic_synonyms([str(t.get("keyword") or "") for t in topics])
        return {
            "key": str(raw_subject),
            "name": saved.name or saved.label,
            "kind": kind,
            "status": "ready",
            "sample_size": len(reviews),
            "topics": _recount(topics, reviews),
            "topics_ready": classified or len(reviews) == 0,
        }

    channel = (
        await db.execute(
            select(Channel).where(Channel.id == ident, Channel.user_id == tenant_id)
        )
    ).scalar_one_or_none()
    if channel is None or channel.platform != "google_reviews":
        return {
            "key": str(raw_subject), "name": None, "kind": kind,
            "status": "unavailable", "sample_size": 0, "topics": [],
            "topics_ready": False, "error_code": "not_found",
        }

    from ..analytics.models import ReviewInsight

    bucket = func.coalesce(ReviewInsight.review_updated_at, ReviewInsight.created_at)
    cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
    rows = (
        await db.execute(
            select(ReviewInsight.review_text, ReviewInsight.rating, ReviewInsight.sentiment)
            .where(
                ReviewInsight.user_id == tenant_id,
                ReviewInsight.channel_id == channel.id,
                ReviewInsight.removed_at.is_(None),
                bucket >= cutoff,
            )
            .order_by(bucket.desc())
            .limit(limits.MAX_REVIEWS_PER_PLACE)
        )
    ).all()
    reviews = [
        {"text": text, "rating": rating, "sentiment": sentiment}
        for text, rating, sentiment in rows
    ]

    topics: list[dict[str, Any]] = []
    feature = compare.boq.feature_id(_own_maps_url(channel))
    if feature:
        try:
            topics = await _cached_topic_names(feature)
        except Exception as exc:
            logger.warning("Google review topics failed for own %s: %s", feature, exc)

    await load_cached_topic_synonyms([str(t.get("keyword") or "") for t in topics])
    return {
        "key": str(raw_subject),
        "name": channel.display_name,
        "kind": kind,
        "status": "ready",
        "sample_size": len(reviews),
        "topics": _recount(topics, reviews),
        "topics_ready": True,
    }


async def fetch_subject_topics(
    db: AsyncSession, tenant_id: str, raw_subjects: list[str],
) -> dict[str, Any]:
    """Return Google topic chips recounted for the admin review window."""
    if not raw_subjects or len(raw_subjects) > compare.MAX_SUBJECTS:
        raise compare.CompareError(
            f"Ask for topics of one to {compare.MAX_SUBJECTS} subjects."
        )
    config = await service.get_config(db)
    window = limits.review_window_days(config)
    subjects = []
    for raw in raw_subjects:
        try:
            subjects.append(await _subject_topics(db, tenant_id, raw, window_days=window))
        except compare.CompareError:
            subjects.append({
                "key": str(raw), "name": None, "kind": "unknown",
                "status": "unavailable", "sample_size": 0, "topics": [],
                "topics_ready": False, "error_code": "invalid_subject",
            })
        except Exception:
            logger.exception("Google review topics failed for subject: %s", raw)
            subjects.append({
                "key": str(raw), "name": None, "kind": "unknown",
                "status": "unavailable", "sample_size": 0, "topics": [],
                "topics_ready": False, "error_code": "topic_failure",
            })
    return {
        "window_days": window,
        "window_label": limits.window_label(window),
        "subjects": subjects,
    }
