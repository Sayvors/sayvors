#!/usr/bin/env python3
"""Read-only: find a review on staging and print its exact identifiers."""
import asyncio
import json
import os

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


def engine():
    url = make_url(os.environ["DATABASE_URL"])
    if url.drivername in ("postgres", "postgresql"):
        url = url.set(drivername="postgresql+asyncpg")
    q = dict(url.query)
    sslmode = q.pop("sslmode", None)
    url = url.set(query=q)
    args = {}
    if sslmode in ("require", "verify-ca", "verify-full"):
        args["ssl"] = True
    elif sslmode == "disable":
        args["ssl"] = False
    return create_async_engine(url, connect_args=args)


async def main():
    eng = engine()
    async with eng.connect() as conn:
        rows = (await conn.execute(text("""
            SELECT i.id, i.review_id, i.channel_id, i.user_id,
                   i.reviewer_name, i.rating, i.replied, i.removed_at,
                   i.created_at, i.review_text,
                   c.display_name, c.platform_user_id, c.listing_key,
                   u.email
            FROM review_insights i
            LEFT JOIN channels c ON c.id = i.channel_id
            LEFT JOIN users u ON u.id = i.user_id
            WHERE i.reviewer_name ILIKE '%Shah%'
               OR i.review_text LIKE '%بہت اچھی سروس%'
               OR i.review_text LIKE '%really good service%'
            ORDER BY i.created_at DESC
            LIMIT 20
        """))).mappings().all()

        out = []
        for r in rows:
            counts = {}
            for table in ("review_replies", "review_issues",
                          "review_staff_mentions", "review_response_logs"):
                counts[table] = int((await conn.execute(
                    text(f"SELECT count(*) FROM {table} WHERE review_id = :rid"),
                    {"rid": r["review_id"]},
                )).scalar_one())
            out.append({
                "insight_id": r["id"],
                "review_id": r["review_id"],
                "channel_id": r["channel_id"],
                "tenant_id": r["user_id"],
                "tenant_email": r["email"],
                "location": r["display_name"],
                "google_account": r["platform_user_id"],
                "google_location": r["listing_key"],
                "reviewer": r["reviewer_name"],
                "rating": r["rating"],
                "replied": r["replied"],
                "removed_at": str(r["removed_at"]) if r["removed_at"] else None,
                "created_at": str(r["created_at"]),
                "text_head": (r["review_text"] or "")[:100],
                "counts": counts,
            })
        print(json.dumps(out, indent=2, ensure_ascii=True))
    await eng.dispose()


asyncio.run(main())
