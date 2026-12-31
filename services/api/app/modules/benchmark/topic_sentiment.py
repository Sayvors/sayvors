"""Per-location topic sentiment, computed by a small local multilingual model.

The comparison page shows Google's own review topics per location. Google gives
the topic vocabulary and lifetime counts, but the page must describe the admin
window, so this module:

1. Reads the window reviews Sayvors already holds (bounded to 250).
2. Uses a bilingual rule match to find the reviews that mention each topic.
3. Classifies only those matched reviews with a small local multilingual
   sentiment model (DistilBERT int8 ONNX, ~136 MB, CPU) into positive /
   neutral / negative.
4. Writes the per-topic counts back onto ``benchmark_places.review_topics``.

Design constraints (1M+ tenants):

- The model is a process-wide singleton, loaded once, never per request.
- The model is downloaded once to a cache directory and reused offline.
- Work is bounded: <=250 reviews, <=12 topics, one place at a time.
- The read path never calls the model; it serves the cached counts.
- Any model failure falls back to rating-based sentiment, never a blank column.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tokenizers import Tokenizer

from . import compare, limits, service, topics
from .models import BenchmarkPlace

logger = logging.getLogger(__name__)

# Keep in sync with topics.MAX_TOPICS; the worker never exceeds it.
MAX_TOPICS = topics.MAX_TOPICS
# A single inference pass is cheap; batch the matched reviews per topic.
_BATCH_SIZE = 32
_MAX_SEQ = 256

_MODEL_URL = (
    "https://huggingface.co/onnx-community/"
    "multilingual-sentiment-analysis-ONNX/resolve/main/onnx/model_int8.onnx"
)
_TOKENIZER_URL = (
    "https://huggingface.co/onnx-community/"
    "multilingual-sentiment-analysis-ONNX/resolve/main/tokenizer.json"
)
_MODEL_SIZE_MIN = 50 * 1024 * 1024  # 50 MB sanity floor for the int8 model
_TOKENIZER_SIZE_MIN = 100_000

# DistilBERT 5-class logit index -> 3-class sentiment bucket.
_ID_TO_LABEL = {
    0: "negative",  # Very Negative
    1: "negative",  # Negative
    2: "neutral",   # Neutral
    3: "positive",  # Positive
    4: "positive",  # Very Positive
}

# Process-wide singleton. Loading is lazy and guarded so concurrent workers on
# the same process share one model instead of each paying the ~200 MB cost.
_session: Any = None
_tokenizer: Any = None
_model_lock = threading.Lock()
_model_failed_permanently = False


class TopicSentimentUnavailable(Exception):
    """The local sentiment model could not be loaded; use the rule fallback."""


def _model_dir() -> Path:
    base = os.environ.get("SAYVORS_MODEL_CACHE") or str(Path.home() / ".cache" / "sayvors-models")
    return Path(base) / "topic-sentiment"


def _download_once_sync(url: str, destination: Path, min_bytes: int) -> Path:
    """Download a model asset to a cache file, atomically and idempotently.

    Runs synchronously because the model loader executes in a worker thread via
    ``asyncio.to_thread``. The final rename is atomic so concurrent downloaders
    do not corrupt the cache file.
    """
    if destination.exists() and destination.stat().st_size >= min_bytes:
        return destination
    tmp = destination.with_suffix(destination.suffix + ".tmp")
    headers = {"User-Agent": "sayvors-benchmark"}
    with httpx.Client(timeout=600, headers=headers, follow_redirects=True) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            tmp.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as handle:
                for chunk in response.iter_bytes(chunk_size=1 << 20):
                    handle.write(chunk)
    if tmp.stat().st_size < min_bytes:
        tmp.unlink(missing_ok=True)
        raise TopicSentimentUnavailable("downloaded model asset is too small")
    tmp.replace(destination)
    return destination


def _load_agent() -> Any:
    """Load the ONNX int8 multilingual sentiment model once per process.

    Returns the ONNX Runtime session. Thread-safe and shared across all worker
    tasks in this process. Transient download failures are not cached as
    permanent so the next worker cycle can retry.
    """
    global _session, _tokenizer, _model_failed_permanently
    if _session is not None:
        return _session
    if _model_failed_permanently:
        raise TopicSentimentUnavailable("model load previously failed permanently")
    with _model_lock:
        if _session is not None:
            return _session
        if _model_failed_permanently:
            raise TopicSentimentUnavailable("model load previously failed permanently")
        try:
            import onnxruntime as ort
        except Exception as exc:
            _model_failed_permanently = True
            logger.error("onnxruntime unavailable: %s", exc, exc_info=True)
            raise TopicSentimentUnavailable(str(exc)) from exc

        try:
            directory = _model_dir()
            model_path = _download_once_sync(_MODEL_URL, directory / "model_int8.onnx", _MODEL_SIZE_MIN)
            tokenizer_path = _download_once_sync(_TOKENIZER_URL, directory / "tokenizer.json", _TOKENIZER_SIZE_MIN)
            _tokenizer = Tokenizer.from_file(str(tokenizer_path))
            session_options = ort.SessionOptions()
            session_options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
            _session = ort.InferenceSession(
                str(model_path),
                sess_options=session_options,
                providers=["CPUExecutionProvider"],
            )
            logger.info("Topic sentiment model loaded from %s", directory)
            return _session
        except TopicSentimentUnavailable:
            # Download/size failures may be transient (network/cache). Do not
            # poison the process; let the next cycle retry.
            raise
        except Exception as exc:
            logger.error("sentiment model failed to load: %s", exc, exc_info=True)
            raise TopicSentimentUnavailable(str(exc)) from exc


def _classify(agent: Any, texts: list[str]) -> list[str]:
    """Return positive/neutral/negative for each text in one batched pass."""
    if agent is None or _tokenizer is None:
        return ["neutral"] * len(texts)
    out: list[str] = []
    for start in range(0, len(texts), _BATCH_SIZE):
        batch = texts[start : start + _BATCH_SIZE]
        try:
            encodings = [_tokenizer.encode(text or "") for text in batch]
            max_len = min(_MAX_SEQ, max((len(enc.ids) for enc in encodings), default=1))
            max_len = max(max_len, 1)
            input_ids = np.zeros((len(batch), max_len), dtype=np.int64)
            attention_mask = np.zeros((len(batch), max_len), dtype=np.int64)
            for row, enc in enumerate(encodings):
                ids = enc.ids[:_MAX_SEQ]
                input_ids[row, : len(ids)] = ids
                attention_mask[row, : len(ids)] = 1

            feeds: dict[str, np.ndarray] = {}
            for spec in agent.get_inputs():
                if spec.name == "input_ids":
                    feeds[spec.name] = input_ids
                elif spec.name == "attention_mask":
                    feeds[spec.name] = attention_mask
                else:
                    feeds[spec.name] = np.zeros((len(batch), max_len), dtype=np.int64)

            logits = agent.run(None, feeds)[0]
            label_ids = logits.argmax(axis=1)
            for label_id in label_ids:
                out.append(_ID_TO_LABEL.get(int(label_id), "neutral"))
        except Exception:
            logger.exception("sentiment predict failed for a batch")
            out.extend(["neutral"] * len(batch))
    return out


def _recount_with_model(
    topic_list: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    agent: Any,
) -> list[dict[str, Any]]:
    """Classify matched reviews per topic and return updated topic counts."""
    texts = [topics._review_text(review) for review in reviews]
    sentiments = _classify(agent, texts)

    counted: list[dict[str, Any]] = []
    for topic in topic_list[:MAX_TOPICS]:
        keyword = str(topic.get("keyword") or "").strip()
        topic_id = str(topic.get("id") or "").strip()
        tokens = topics._topic_tokens(keyword)
        if not keyword or not topic_id or not tokens:
            continue
        positive = neutral = negative = 0
        for review, sentiment in zip(reviews, sentiments):
            if not isinstance(review, dict) or not topics._review_matches(tokens, review, keyword):
                continue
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
            "classified": "model",
        })
    return sorted(counted, key=lambda item: (-int(item["total"]), item["keyword"].casefold()))


async def _refresh_saved(db: AsyncSession, saved: BenchmarkPlace, window_days: int) -> bool:
    reviews = compare._reviews_in_window(list(saved.reviews or []), window_days)
    # Always prefer the full Google topic vocabulary; classified saved topics
    # may be a subset (only matched ones) and must not shrink the vocabulary.
    topic_list: list[dict[str, Any]] = []
    topic_fetch_failed = False
    feature = compare.boq.feature_id(saved.maps_url)
    if feature:
        try:
            topic_list = await topics._cached_topic_names(feature)
        except Exception as exc:
            topic_fetch_failed = True
            logger.warning("topics fetch failed for %s: %s", feature, exc)
    if not topic_list:
        # Fallback to saved topics, ignoring the no-matches sentinel.
        topic_list = [
            t for t in topics._saved_topics(saved)
            if isinstance(t, dict) and not t.get("_sentinel")
        ]
    if not topic_list or not reviews:
        # A failed topic fetch is transient: retry next cycle, do not sentinel.
        if topic_fetch_failed and reviews:
            return False
        # Processed, but nothing to classify yet. Without a sentinel the row
        # stays "due" forever (worker churn every cycle) even though a rerun
        # cannot produce a different answer. Record when we checked so a new
        # review or topic can make it due again after RECHECK_DAYS.
        saved.review_topics = [
            {
                "classified": "model",
                "_sentinel": "no_matches",
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
        ]
        return True

    # Fast, cached LLM expansion: translate topic keywords to bilingual
    # match terms once so Arabic reviews match English Google topics.
    syn_start = time.monotonic()
    try:
        await topics.expand_topic_keywords_with_llm(
            db, str(saved.tenant_id), [str(t.get("keyword") or "") for t in topic_list]
        )
    except Exception as exc:
        logger.warning("topic synonym expansion skipped: %s", exc)
    syn_ms = round((time.monotonic() - syn_start) * 1000)
    # The vocabulary/LLM phase is done: close its transaction so inference runs
    # with no idle-in-transaction window. Nothing written yet, so this is safe.
    await db.commit()

    infer_start = time.monotonic()
    try:
        agent = await asyncio.to_thread(_load_agent)
        # ONNX inference is CPU-bound: run it off the event loop so Kafka
        # consumer heartbeats and web requests keep flowing during a batch.
        counted = await asyncio.to_thread(
            _recount_with_model, topic_list, reviews, agent
        )
    except TopicSentimentUnavailable:
        # Rule fallback computed from rating; keep existing counts.
        counted = topics._recount(topic_list, reviews)
    logger.info(
        "topic sentiment profile place=%s topics=%d reviews=%d synonyms_ms=%d inference_ms=%d",
        saved.id, len(topic_list), len(reviews), syn_ms,
        round((time.monotonic() - infer_start) * 1000),
    )

    # Empty classified list means "processed, no topics matched in window".
    # Keep an explicit sentinel so the API/UI can distinguish "not yet
    # processed" from "processed with no matches" without blocking forever.
    saved.review_topics = counted if counted else [{"classified": "model", "_sentinel": "no_matches"}]
    return True


# A no-data sentinel is rechecked after this many days, so newly arrived
# reviews or Google topics eventually get a fresh attempt.
RECHECK_SENTINEL_DAYS = 7


def _topics_classified(topics: list | None) -> bool:
    if not topics:
        return False
    for topic in topics:
        if not isinstance(topic, dict) or topic.get("classified") != "model":
            continue
        if not topic.get("_sentinel"):
            return True
        checked = topic.get("checked_at")
        if not checked:
            # Sentinel written by an older build: trust it once.
            return True
        try:
            when = datetime.fromisoformat(str(checked))
        except ValueError:
            return True
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - when < timedelta(days=RECHECK_SENTINEL_DAYS)
    return False


def _is_classified(saved: BenchmarkPlace) -> bool:
    return _topics_classified(saved.review_topics)


async def refresh_due_topic_sentiment(
    db: AsyncSession, *, limit: int, now=None
) -> dict[str, int]:
    """Recompute topic sentiment for up to ``limit`` unclassified saved places.

    Each place runs in its own short-lived session. A rollback (or a crashed
    connection) expires every ORM attribute regardless of
    ``expire_on_commit``; sharing one session meant the next place's
    ``reviews`` read attempted a synchronous lazy-load inside the async loop
    (MissingGreenlet) and killed the whole batch. Per-place sessions also keep
    one bad row from poisoning the rest of the pass.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    rows = (
        await db.execute(
            select(BenchmarkPlace.id, BenchmarkPlace.review_topics).limit(
                max(1, int(limit) * 4)
            )
        )
    ).all()
    pending_ids = [
        pid for pid, topics in rows if not _topics_classified(topics)
    ][: max(1, int(limit))]
    if not pending_ids:
        return {"places": 0, "refreshed": 0}

    # The query above opened a transaction on the outer session. Close it before
    # the per-place loop: the slow work (LLM + ONNX inference) can exceed the
    # DB idle-in-transaction timeout, and the outer connection would be killed
    # before the worker's ``async with async_session()`` block closes it.
    await db.commit()
    session_factory = async_sessionmaker(db.bind, expire_on_commit=False)
    refreshed = 0
    for place_id in pending_ids:
        async with session_factory() as place_db:
            saved = await place_db.get(BenchmarkPlace, place_id)
            if saved is None or _is_classified(saved):
                continue
            # End the read transaction BEFORE the slow work. Model inference and
            # the synonym LLM call can take minutes; an open idle transaction is
            # killed by Postgres idle_in_transaction_session_timeout and the
            # final commit then fails. expire_on_commit=False keeps the row usable.
            await place_db.commit()
            try:
                if await _refresh_saved(
                    place_db, saved, limits.DEFAULT_REVIEW_WINDOW_DAYS
                ):
                    await place_db.commit()
                    refreshed += 1
                else:
                    await place_db.rollback()
            except Exception:
                # Log the plain id: touching ORM attributes after a failure can
                # itself raise MissingGreenlet and hide the real error.
                logger.exception("topic sentiment refresh failed for %s", place_id)
                await place_db.rollback()
    return {"places": len(pending_ids), "refreshed": refreshed}


# Fast cadence while places are being classified; back off when a cycle made
# no progress (a failing place would otherwise be retried every minute,
# re-running the LLM expansion and model inference forever).
BUSY_INTERVAL_SECONDS = 60
IDLE_INTERVAL_SECONDS = 15 * 60


def next_worker_interval(
    *, places: int, refreshed: int, no_progress_cycles: int
) -> tuple[int, int]:
    """(sleep seconds, new no-progress streak) for one finished cycle.

    Progress resets to the fast cadence. Pending work with no progress doubles
    the wait up to the idle interval. An empty queue goes straight to idle.
    """
    if refreshed > 0:
        return BUSY_INTERVAL_SECONDS, 0
    if places > 0:
        streak = no_progress_cycles + 1
        interval = min(BUSY_INTERVAL_SECONDS * (2 ** (streak - 1)), IDLE_INTERVAL_SECONDS)
        return interval, streak
    return IDLE_INTERVAL_SECONDS, 0


async def run_topic_sentiment_worker() -> None:
    """Periodic bounded worker: one place at a time, model loaded once.

    Fast cadence while classification makes progress, exponential backoff when
    a cycle finds work but finishes none, and the quiet cadence when the
    backlog is clear.
    """
    from ...database import async_session

    no_progress_cycles = 0
    while True:
        interval_seconds = IDLE_INTERVAL_SECONDS
        try:
            async with async_session() as db:
                result = await refresh_due_topic_sentiment(db, limit=25)
            places = int(result.get("places", 0))
            refreshed = int(result.get("refreshed", 0))
            interval_seconds, no_progress_cycles = next_worker_interval(
                places=places,
                refreshed=refreshed,
                no_progress_cycles=no_progress_cycles,
            )
            if places:
                logger.info(
                    "Topic sentiment pass: %s (next in %ss)", result, interval_seconds
                )
        except Exception:
            logger.exception("topic sentiment worker failed")
        await asyncio.sleep(interval_seconds)
