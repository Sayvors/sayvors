"""Warm the cross-tenant benchmark place cache from existing rows (safe re-run).

The cache table is empty on first deploy. Until a place is fetched again, every
tenant keeps reading its own row, which is correct — this script only shortens
the cold start by copying the newest saved payload per distinct Google place.

Default is a dry-run report. Nothing is written unless ``--apply`` is passed.

Usage (from services/api, venv active):
    python scripts/backfill_benchmark_place_cache.py            # report only
    python scripts/backfill_benchmark_place_cache.py --apply
    python scripts/backfill_benchmark_place_cache.py --apply --limit 5000
    python scripts/backfill_benchmark_place_cache.py --apply --batch 250

The script is idempotent and resumable: existing cache variants are skipped, and
a batch that races a live fetch is retried row-by-row (insert-if-absent).
"""
import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import async_session  # noqa: E402
from app.modules.benchmark import place_cache, service  # noqa: E402
from app.modules.benchmark.models import (  # noqa: E402
    BenchmarkPlace,
    BenchmarkPlaceCache,
)

logger = logging.getLogger("backfill_benchmark_place_cache")

DEFAULT_BATCH = 200


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write cache rows (without it this is a report only)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="maximum distinct places to scan (0 = all)",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=DEFAULT_BATCH,
        help=f"place ids per batch (default {DEFAULT_BATCH})",
    )
    return parser.parse_args()


def _payload_from_row(row: BenchmarkPlace) -> dict:
    return {
        "place_id": row.place_id,
        "name": row.name,
        "address": row.address,
        "types": row.types,
        "rating": row.rating,
        "review_count": row.review_count,
        "reviews": row.reviews,
        "photos": row.photos,
        "reviews_per_score": row.reviews_per_score,
        "review_topics": row.review_topics,
        "maps_url": row.maps_url,
        "thumbnail": row.thumbnail,
    }


async def _newest_rows(db, place_ids: list[str]) -> dict[str, BenchmarkPlace]:
    """Newest saved row per place id; ties are irrelevant for public data."""
    rows = (
        await db.execute(
            select(BenchmarkPlace)
            .where(BenchmarkPlace.place_id.in_(place_ids))
            .order_by(BenchmarkPlace.fetched_at.desc().nulls_last())
        )
    ).scalars().all()
    newest: dict[str, BenchmarkPlace] = {}
    for row in rows:
        newest.setdefault(row.place_id, row)
    return newest


async def _backfill_batch(
    db,
    place_ids: list[str],
    *,
    source: str,
    window_days: int,
    language: str,
    apply: bool,
) -> tuple[int, int, int]:
    """Return (backfilled, skipped_existing, skipped_no_data)."""
    newest = await _newest_rows(db, place_ids)
    existing_ids = set(
        (
            await db.execute(
                select(BenchmarkPlaceCache.place_id).where(
                    BenchmarkPlaceCache.place_id.in_(place_ids),
                    BenchmarkPlaceCache.source == source,
                    BenchmarkPlaceCache.window_days == window_days,
                    BenchmarkPlaceCache.language == language,
                )
            )
        ).scalars().all()
    )
    backfilled = skipped_existing = skipped_no_data = 0
    pending: list[tuple[str, dict, datetime]] = []
    for place_id in place_ids:
        row = newest.get(place_id)
        if row is None or row.fetched_at is None:
            skipped_no_data += 1
            continue
        if place_id in existing_ids:
            skipped_existing += 1
            continue
        fetched_at = row.fetched_at
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        pending.append((place_id, _payload_from_row(row), fetched_at))

    if not apply or not pending:
        return len(pending), skipped_existing, skipped_no_data

    for place_id, payload, fetched_at in pending:
        db.add(
            BenchmarkPlaceCache(
                place_id=place_id,
                source=source,
                window_days=window_days,
                language=language,
                payload=payload,
                payload_hash=place_cache._digest(payload),
                fetched_at=fetched_at,
                last_attempt_at=fetched_at,
            )
        )
    try:
        await db.commit()
        backfilled = len(pending)
    except IntegrityError:
        # A live fetch inserted the same variant first. Retry row-by-row so one
        # race cannot discard the rest of the batch.
        await db.rollback()
        backfilled = 0
        for place_id, payload, fetched_at in pending:
            entry = await place_cache.get_entry(
                db, place_id, source, window_days, language
            )
            if entry is not None:
                skipped_existing += 1
                continue
            db.add(
                BenchmarkPlaceCache(
                    place_id=place_id,
                    source=source,
                    window_days=window_days,
                    language=language,
                    payload=payload,
                    payload_hash=place_cache._digest(payload),
                    fetched_at=fetched_at,
                    last_attempt_at=fetched_at,
                )
            )
            try:
                await db.commit()
                backfilled += 1
            except IntegrityError:
                await db.rollback()
                skipped_existing += 1
    return backfilled, skipped_existing, skipped_no_data


async def main() -> None:
    args = _parse_args()
    async with async_session() as db:
        config = await service.get_config(db)
        source, window_days, language = place_cache.variant(config)
        print(
            f"variant source={source} window={window_days} language={language} "
            f"apply={args.apply}"
        )

        scanned = backfilled = skipped_existing = skipped_no_data = 0
        last_id: str | None = None
        while True:
            stmt = select(BenchmarkPlace.place_id).distinct()
            if last_id is not None:
                stmt = stmt.where(BenchmarkPlace.place_id > last_id)
            place_ids = (
                await db.execute(
                    stmt.order_by(BenchmarkPlace.place_id).limit(args.batch)
                )
            ).scalars().all()
            if not place_ids:
                break
            if args.limit and scanned + len(place_ids) > args.limit:
                place_ids = place_ids[: max(0, args.limit - scanned)]
            if not place_ids:
                break

            got, existing, no_data = await _backfill_batch(
                db,
                list(place_ids),
                source=source,
                window_days=window_days,
                language=language,
                apply=args.apply,
            )
            scanned += len(place_ids)
            backfilled += got
            skipped_existing += existing
            skipped_no_data += no_data
            last_id = place_ids[-1]
            print(
                f"scanned={scanned} would_backfill={backfilled} "
                f"existing={skipped_existing} no_data={skipped_no_data}"
            )
            if args.limit and scanned >= args.limit:
                break

        print(
            f"done scanned={scanned} backfilled={backfilled} "
            f"existing={skipped_existing} no_data={skipped_no_data}"
        )
        if not args.apply:
            print("dry run: pass --apply to write cache rows")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
