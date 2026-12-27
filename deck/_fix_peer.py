"""Fix competitor sample: add owner answers + a 100-day-old baseline snapshot."""
import asyncio, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"
PLACE = "ChIJdeckpeer000001"


async def main():
    from app.database import async_session
    from app.modules.benchmark.models import BenchmarkPlace, BenchmarkSnapshot
    from sqlalchemy import select, text

    async with async_session() as db:
        peer = (await db.execute(
            select(BenchmarkPlace).where(BenchmarkPlace.tenant_id == TENANT, BenchmarkPlace.place_id == PLACE)
        )).scalar_one()
        now = datetime.now(timezone.utc)
        base = now - timedelta(days=1)
        # 16 reviews, 12 with an owner answer -> 75% response rate
        reviews = [
            (5, "Great food and fast service.", 2, True),
            (5, "Best in the area.", 4, True),
            (5, "Friendly staff, clean place.", 6, True),
            (4, "Good but a bit pricey.", 8, True),
            (5, "Loved the atmosphere.", 10, True),
            (5, "Excellent quality.", 12, True),
            (4, "Nice staff, quick service.", 14, True),
            (5, "Will come back.", 16, True),
            (5, "Great value.", 18, True),
            (5, "Highly recommend.", 20, True),
            (4, "Tasty food.", 22, True),
            (5, "Amazing experience.", 24, True),
            (5, "Very good service.", 26, False),
            (3, "Average, a bit slow.", 27, False),
            (2, "Waited too long.", 28, False),
            (5, "Delicious!", 29, False),
        ]
        peer.reviews = [
            {
                "rating": r,
                "publish_time": (base - timedelta(days=d)).isoformat(),
                "text": text_,
                "reviewer": f"Guest {i + 1}",
                "author": f"Guest {i + 1}",
                **({"owner_answer": "Thank you for your feedback — we appreciate you visiting Dune Grill!"} if answered else {}),
            }
            for i, (r, text_, d, answered) in enumerate(reviews)
        ]
        peer.rating = 4.1
        peer.review_count = 612
        peer.reviews_per_score = {"1": 20, "2": 25, "3": 50, "4": 160, "5": 357}
        peer.fetched_at = now - timedelta(hours=2)
        await db.commit()

        # baseline snapshot older than the 90-day window
        old = (await db.execute(text(
            "select id from benchmark_snapshots where place_id=:p and fetched_at <= :c"
        ), {"p": peer.id, "c": now - timedelta(days=90)})).scalar_one_or_none()
        if old is None:
            await db.execute(text(
                "insert into benchmark_snapshots (id, place_id, tenant_id, rating, review_count, reviews, fetched_at) "
                "values (:id,:p,:t,4.0,592,'[]'::json,:f)"
            ), {"id": str(uuid.uuid4()), "p": peer.id, "t": TENANT,
                "f": now - timedelta(days=100)})
            await db.commit()
            print("inserted 100-day baseline snapshot")
        else:
            print("old baseline exists", old)
    print("peer fixed")


if __name__ == "__main__":
    asyncio.run(main())
