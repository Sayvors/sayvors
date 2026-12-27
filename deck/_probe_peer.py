import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        rows = (await c.execute(text(
            "select id, place_id, fetched_at, review_count, rating from benchmark_snapshots where tenant_id=:t order by fetched_at"
        ), {"t": "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"})).all()
        for r in rows:
            print(r)
        p = (await c.execute(text(
            "select id, place_id, name, rating, review_count, fetched_at from benchmark_places where tenant_id=:t"
        ), {"t": "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"})).all()
        print(p)

asyncio.run(main())
