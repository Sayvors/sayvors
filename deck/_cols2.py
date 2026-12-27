import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        for t in ("leads", "location_posts"):
            rows = (await c.execute(text(
                "select column_name from information_schema.columns where table_name=:t and is_nullable='NO' order by ordinal_position"
            ), {"t": t})).scalars().all()
            print(t, "NOT NULL ->", rows)

asyncio.run(main())
