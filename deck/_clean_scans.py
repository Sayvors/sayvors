import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"

async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        # Delete every scan except the one my seed created (the 2-alert scan).
        rows = (await c.execute(text("select id, alerts_created, created_at from guard_brand_scans where tenant_id=:t order by created_at"), {"t": TENANT})).all()
        print("scans:", rows)
        for sid, alerts_created, created_at in rows:
            if (alerts_created or 0) != 2:
                await c.execute(text("delete from guard_brand_scans where id=:i"), {"i": sid})
                print("deleted scan", sid, "alerts_created", alerts_created)
        rows = (await c.execute(text("select id, alerts_created, created_at from guard_brand_scans where tenant_id=:t"), {"t": TENANT})).all()
        print("remaining:", rows)

asyncio.run(main())
