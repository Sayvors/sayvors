import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        for t in ("guard_states", "guard_brands", "guard_brand_keywords", "guard_brand_scans", "guard_alerts", "guard_whitelist_locations", "benchmark_places", "benchmark_snapshots"):
            rows = (await c.execute(text("select column_name from information_schema.columns where table_name=:t order by ordinal_position"), {"t": t})).scalars().all()
            print(t, "->", rows)
asyncio.run(main())