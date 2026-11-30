#!/usr/bin/env python3
"""Delete one review's cached Sayvors rows so the next poll re-fetches it.

Safe by default: dry-run unless --apply is passed. Every statement is scoped
to one review id + one channel (and optionally one tenant), so it cannot touch
another branch or another customer's review.

On --apply the matched rows are written to a JSON backup first (default
/tmp/review_backup_<uuid>.json), so the delete is reversible by hand.

Deleted:
    review_staff_mentions, review_response_logs, review_replies,
    review_issues, review_insights

Kept (reported, not deleted):
    review_requests, connect_import_items

Usage:
    $env:DATABASE_URL = "postgresql://user:pass@host:5432/sayvors?sslmode=require"

    # preview
    python delete_review.py --review-id "accounts/.../reviews/..." \
        --channel-id "1f5a..." --tenant-id "c21c..."

    # execute (backup is automatic)
    python delete_review.py --review-id "accounts/.../reviews/..." \
        --channel-id "1f5a..." --tenant-id "c21c..." --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

LOG_REVIEW_ID_LEN = 120

# Deleted in dependency-safe order: dependants first, the insight last.
DELETE_TABLES = (
    "review_staff_mentions",
    "review_response_logs",
    "review_replies",
    "review_issues",
    "review_insights",
)


def _engine(raw_url: str):
    url = make_url(raw_url)
    if url.drivername in ("postgres", "postgresql"):
        url = url.set(drivername="postgresql+asyncpg")
    elif url.drivername != "postgresql+asyncpg":
        raise SystemExit(
            f"Unsupported DATABASE_URL scheme {url.drivername!r}; "
            "expected postgresql:// or postgresql+asyncpg://"
        )

    # asyncpg does not understand libpq's ?sslmode=; translate it.
    query = dict(url.query)
    sslmode = query.pop("sslmode", None)
    url = url.set(query=query)
    connect_args: dict = {}
    if sslmode in ("require", "verify-ca", "verify-full"):
        connect_args["ssl"] = True
    elif sslmode == "disable":
        connect_args["ssl"] = False
    return create_async_engine(url, connect_args=connect_args)


def _where(tenant: bool) -> dict[str, str]:
    """WHERE clause per table, keyed by table name (deleted tables only)."""
    m = "(review_id = :full OR left(review_id, :prefix_len) = :prefix)"
    return {
        "review_staff_mentions": (
            f"channel_id = :channel AND {m}"
            + (" AND user_id = :tenant" if tenant else "")
        ),
        "review_response_logs": (
            f"(channel_id = :channel OR channel_id IS NULL) AND {m}"
            + (" AND tenant_id = :tenant" if tenant else "")
        ),
        "review_replies": f"channel_id = :channel AND {m}",
        "review_issues": (
            f"channel_id = :channel AND {m}"
            + (" AND tenant_id = :tenant" if tenant else "")
        ),
        "review_insights": (
            f"channel_id = :channel AND {m}"
            + (" AND user_id = :tenant" if tenant else "")
        ),
    }


def _count_sql(tenant: bool) -> dict[str, str]:
    m = "(review_id = :full OR left(review_id, :prefix_len) = :prefix)"
    out = {
        table: f"SELECT count(*) FROM {table} WHERE {where}"
        for table, where in _where(tenant).items()
    }
    # Reported, never deleted.
    out["review_requests (kept)"] = (
        f"SELECT count(*) FROM review_requests WHERE {m}"
        + (" AND user_id = :tenant" if tenant else "")
    )
    out["connect_import_items (kept)"] = (
        f"SELECT count(*) FROM connect_import_items "
        f"WHERE channel_id = :channel AND {m}"
    )
    return out


def _backup_sql(tenant: bool) -> dict[str, str]:
    return {
        table: (
            f"SELECT row_to_json(t)::text FROM "
            f"(SELECT * FROM {table} WHERE {where}) t"
        )
        for table, where in _where(tenant).items()
    }


def _params(args) -> dict:
    return {
        "full": args.review_id,
        "prefix": args.review_id[:LOG_REVIEW_ID_LEN],
        "prefix_len": LOG_REVIEW_ID_LEN,
        "channel": args.channel_id,
        **({"tenant": args.tenant_id} if args.tenant_id else {}),
    }


def _validate(args) -> None:
    if "/reviews/" not in args.review_id or len(args.review_id) < 30:
        raise SystemExit("--review-id does not look like a Google review resource name.")
    if len(args.channel_id) != 36:
        raise SystemExit("--channel-id must be the 36-character channel UUID.")
    if args.tenant_id and len(args.tenant_id) != 36:
        raise SystemExit("--tenant-id must be the 36-character tenant UUID.")


async def _backup(conn, tenant: bool, params: dict, path: str) -> dict[str, int]:
    payload = {}
    counts = {}
    for table, sql in _backup_sql(tenant).items():
        rows = (await conn.execute(text(sql), params)).scalars().all()
        payload[table] = [json.loads(row) for row in rows]
        counts[table] = len(rows)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)
    return counts


async def _run(args) -> int:
    params = _params(args)
    tenant = bool(args.tenant_id)
    engine = _engine(args.database_url or os.environ.get("DATABASE_URL", ""))

    async with engine.connect() as conn:
        matched = {}
        for name, sql in _count_sql(tenant).items():
            matched[name] = int((await conn.execute(text(sql), params)).scalar_one())

        summary = {
            "database": f"{conn.engine.url.host}/{conn.engine.url.database}",
            "review_id": args.review_id,
            "channel_id": args.channel_id,
            "tenant_id": args.tenant_id,
            "mode": "apply" if args.apply else "dry-run",
            "matched": matched,
        }

        if not args.apply:
            summary["next"] = "Re-run with --apply to delete the rows above."
            await engine.dispose()
            print(json.dumps(summary, indent=2))
            return 0

        backup_path = args.backup or os.path.join(
            "/tmp", f"review_backup_{time.strftime('%Y%m%d_%H%M%S')}.json"
        )
        summary["backup"] = {
            "path": backup_path,
            "rows": await _backup(conn, tenant, params, backup_path),
        }

        deleted = {}
        async with engine.begin() as tx:
            for table in DELETE_TABLES:
                where = _where(tenant)[table]
                result = await tx.execute(
                    text(f"DELETE FROM {table} WHERE {where}"), params
                )
                deleted[table] = int(result.rowcount or 0)
        summary["deleted"] = deleted

    await engine.dispose()
    print(json.dumps(summary, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(
        description="Delete one review's cached rows so the next poll re-fetches it."
    )
    p.add_argument("--review-id", required=True)
    p.add_argument("--channel-id", required=True)
    p.add_argument("--tenant-id", default=None)
    p.add_argument("--database-url", default=None)
    p.add_argument("--backup", default=None,
                   help="Backup JSON path (default /tmp/review_backup_<time>.json)")
    p.add_argument("--apply", action="store_true",
                   help="Actually delete. Without this the script is a dry run.")
    args = p.parse_args()

    _validate(args)
    if not (args.database_url or os.environ.get("DATABASE_URL")):
        raise SystemExit("Set DATABASE_URL or pass --database-url.")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
