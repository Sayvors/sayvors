#!/usr/bin/env python3
"""Read-only target inspection before deletion."""
import asyncio
import json
import os

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

REVIEW_ID = (
    "accounts/117767562410497296372/locations/181507565693476724/reviews/"
    "AbFvOqnPO5Ob5MZn7p7lKzUk1qcLVHqXjiZoqRwPZNosb4ZsG66mHnEDHFeb78ESp4s9yvqYp-zhBw"
)
CHANNEL_ID = "74295306-41cb-41cd-abfd-5449eb23b7f9"
TENANT_ID = "078266b3-fa98-4ab4-bd8c-45b942661bfe"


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
    params = {"r": REVIEW_ID, "c": CHANNEL_ID, "t": TENANT_ID}
    async with eng.connect() as conn:
        out = {}
        out["insights"] = [dict(r) for r in (await conn.execute(text(
            "SELECT id, reviewer_name, replied, replied_at, removed_at "
            "FROM review_insights WHERE review_id = :r AND channel_id = :c "
            "AND user_id = :t"
        ), params)).mappings()]
        out["replies"] = [dict(r) for r in (await conn.execute(text(
            "SELECT id, status, generation_attempt, left(reply_text, 100) AS text, "
            "error, created_at FROM review_replies "
            "WHERE review_id = :r AND channel_id = :c"
        ), params)).mappings()]
        out["issues"] = [dict(r) for r in (await conn.execute(text(
            "SELECT id, status, ticket_number, left(coalesce(summary,''),100) AS summary "
            "FROM review_issues WHERE review_id = :r AND channel_id = :c AND tenant_id = :t"
        ), params)).mappings()]
        out["logs"] = int((await conn.execute(text(
            "SELECT count(*) FROM review_response_logs "
            "WHERE review_id = :r OR left(review_id, 120) = left(:r, 120)"
        ), params)).scalar_one())
        print(json.dumps(out, indent=2, ensure_ascii=True, default=str))
    await eng.dispose()


asyncio.run(main())
