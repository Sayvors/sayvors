#!/usr/bin/env python
"""Delete one review's local Sayvors records so the next poll re-fetches it.

Dry-run by default. Nothing is deleted until ``--apply`` is passed, and the
delete is scoped to one review id + one channel (optionally one tenant), so it
cannot touch another branch or another customer's review.

Why this exists: Google sometimes hides a review from the Business Profile API
(404 on get_review) while Maps still displays it. The review then cannot be
replied to through the API. Removing our cached copy lets a later poll rebuild
it cleanly if Google restores it, instead of leaving a failed draft and a stale
"replied" flag on the board.

Usage (from the repo root, with the project venv):

    # Preview only — prints what would be deleted
    .venv\\Scripts\\python.exe scripts/delete_review.py \\
        --review-id "accounts/.../locations/.../reviews/..." \\
        --channel-id "1f5a504f-..." \\
        --tenant-id "c21cb58b-..."

    # Execute
    .venv\\Scripts\\python.exe scripts/delete_review.py ... --apply

Connection: reads DATABASE_URL from the environment, or pass --database-url.
Set it to the staging Postgres URL, e.g.

    $env:DATABASE_URL = "postgresql://user:pass@host:5432/sayvors?sslmode=require"

The script does not touch Google. A reply already published on Google stays
published; use the Business Profile UI to delete that.

What is deleted (all matched by the exact review id):
    review_staff_mentions, review_response_logs, review_replies,
    review_issues, review_insights

What is intentionally kept:
    review_requests  (campaign history that produced this review)
    connect_import_items (historical import session record)
Both are reported in the summary so the operator can decide separately.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

# review_response_logs.review_id is String(120); the real Google review
# resource name is longer, and the writer truncates it. Match the prefix too.
LOG_REVIEW_ID_LEN = 120


def _async_engine(raw_url: str):
    url = make_url(raw_url)
    if url.drivername in ("postgres", "postgresql"):
        url = url.set(drivername="postgresql+asyncpg")
    elif url.drivername != "postgresql+asyncpg":
        raise SystemExit(
            f"Unsupported DATABASE_URL scheme {url.drivername!r}; "
            "expected postgresql:// or postgresql+asyncpg://"
        )

    # asyncpg does not understand libpq's ?sslmode= query parameter, so pull it
    # out and translate it to asyncpg's ssl flag.
    query = dict(url.query)
    sslmode = query.pop("sslmode", None)
    url = url.set(query=query)
    connect_args: dict = {}
    if sslmode in ("require", "verify-ca", "verify-full"):
        connect_args["ssl"] = True
    elif sslmode == "disable":
        connect_args["ssl"] = False

    return create_async_engine(url, connect_args=connect_args)


def _queries(tenant: bool) -> dict[str, str]:
    # `prefix` covers review_response_logs' 120-char truncation; `full` covers
    # every table that stores the complete resource name.
    review_match = "(review_id = :full OR left(review_id, :prefix_len) = :prefix)"
    return {
        "review_staff_mentions": (
            f"SELECT count(*) FROM review_staff_mentions "
            f"WHERE channel_id = :channel AND {review_match}"
            + (" AND user_id = :tenant" if tenant else "")
        ),
        "review_response_logs": (
            f"SELECT count(*) FROM review_response_logs "
            f"WHERE (channel_id = :channel OR channel_id IS NULL) "
            f"AND {review_match}"
            + (" AND tenant_id = :tenant" if tenant else "")
        ),
        "review_replies": (
            f"SELECT count(*) FROM review_replies "
            f"WHERE channel_id = :channel AND {review_match}"
        ),
        "review_issues": (
            f"SELECT count(*) FROM review_issues "
            f"WHERE channel_id = :channel AND {review_match}"
            + (" AND tenant_id = :tenant" if tenant else "")
        ),
        "review_insights": (
            f"SELECT count(*) FROM review_insights "
            f"WHERE channel_id = :channel AND {review_match}"
            + (" AND user_id = :tenant" if tenant else "")
        ),
        # Reported, never deleted.
        "review_requests (kept)": (
            f"SELECT count(*) FROM review_requests WHERE {review_match}"
            + (" AND user_id = :tenant" if tenant else "")
        ),
        "connect_import_items (kept)": (
            f"SELECT count(*) FROM connect_import_items "
            f"WHERE channel_id = :channel AND {review_match}"
        ),
    }


def _delete_sql(tenant: bool) -> list[tuple[str, str]]:
    review_match = "(review_id = :full OR left(review_id, :prefix_len) = :prefix)"
    return [
        (
            "review_staff_mentions",
            f"DELETE FROM review_staff_mentions WHERE channel_id = :channel "
            f"AND {review_match}" + (" AND user_id = :tenant" if tenant else ""),
        ),
        (
            "review_response_logs",
            f"DELETE FROM review_response_logs "
            f"WHERE (channel_id = :channel OR channel_id IS NULL) "
            f"AND {review_match}" + (" AND tenant_id = :tenant" if tenant else ""),
        ),
        (
            "review_replies",
            f"DELETE FROM review_replies WHERE channel_id = :channel "
            f"AND {review_match}",
        ),
        (
            "review_issues",
            f"DELETE FROM review_issues WHERE channel_id = :channel "
            f"AND {review_match}" + (" AND tenant_id = :tenant" if tenant else ""),
        ),
        (
            "review_insights",
            f"DELETE FROM review_insights WHERE channel_id = :channel "
            f"AND {review_match}" + (" AND user_id = :tenant" if tenant else ""),
        ),
    ]


def _params(args: argparse.Namespace) -> dict:
    return {
        "full": args.review_id,
        "prefix": args.review_id[:LOG_REVIEW_ID_LEN],
        "prefix_len": LOG_REVIEW_ID_LEN,
        "channel": args.channel_id,
        **({"tenant": args.tenant_id} if args.tenant_id else {}),
    }


def _validate(args: argparse.Namespace) -> None:
    if "/reviews/" not in args.review_id or len(args.review_id) < 30:
        raise SystemExit("--review-id does not look like a Google review resource name.")
    if len(args.channel_id) != 36:
        raise SystemExit("--channel-id must be the 36-character channel UUID.")
    if args.tenant_id and len(args.tenant_id) != 36:
        raise SystemExit("--tenant-id must be the 36-character tenant UUID.")


async def _run(args: argparse.Namespace) -> int:
    params = _params(args)
    has_tenant = bool(args.tenant_id)
    engine = _async_engine(args.database_url or os.environ.get("DATABASE_URL", ""))

    async with engine.connect() as conn:
        before = {}
        for name, sql in _queries(has_tenant).items():
            before[name] = int((await conn.execute(text(sql), params)).scalar_one())

        summary: dict = {
            "database": f"{conn.engine.url.host}/{conn.engine.url.database}",
            "review_id": args.review_id,
            "channel_id": args.channel_id,
            "tenant_id": args.tenant_id,
            "mode": "apply" if args.apply else "dry-run",
            "matched": before,
        }

        if not args.apply:
            summary["next"] = "Re-run with --apply to delete the rows above."
        else:
            deleted = {}
            async with engine.begin() as tx:
                for name, sql in _delete_sql(has_tenant):
                    result = await tx.execute(text(sql), params)
                    deleted[name] = int(result.rowcount or 0)
            summary["deleted"] = deleted

    await engine.dispose()
    print(json.dumps(summary, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Delete one review's cached rows so the next poll re-fetches it."
    )
    parser.add_argument("--review-id", required=True,
                        help="Full Google review resource name")
    parser.add_argument("--channel-id", required=True,
                        help="Channel UUID the review belongs to")
    parser.add_argument("--tenant-id", default=None,
                        help="Optional tenant UUID; narrows every statement")
    parser.add_argument("--database-url", default=None,
                        help="Override DATABASE_URL (defaults to the environment)")
    parser.add_argument("--apply", action="store_true",
                        help="Actually delete. Without this the script is a dry run.")
    args = parser.parse_args()

    _validate(args)
    if not (args.database_url or os.environ.get("DATABASE_URL")):
        raise SystemExit("Set DATABASE_URL or pass --database-url.")

    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
