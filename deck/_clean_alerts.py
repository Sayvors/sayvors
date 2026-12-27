import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"
KEEP = ("Saffron & Co. \u2014 Delivery (unofficial)", "saffronco-offers.example")

async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        r = await c.execute(
            text("delete from guard_alerts where tenant_id=:t and listing_name not in (:a, :b)"),
            {"t": TENANT, "a": KEEP[0], "b": KEEP[1]},
        )
        print("deleted", r.rowcount)
        rows = (await c.execute(text("select alert_type, listing_name from guard_alerts where tenant_id=:t"), {"t": TENANT})).all()
        print(rows)

asyncio.run(main())
