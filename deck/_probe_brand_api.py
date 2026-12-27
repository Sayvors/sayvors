import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import async_session
    from app.modules.guard import brand_protection
    tenant = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"
    async with async_session() as db:
        try:
            out = await brand_protection.brand_overview(db, tenant)
            print("OK keys:", list(out.keys()))
            print("alerts_summary:", out.get("alerts_summary"))
            print("whitelist:", len(out.get("whitelist") or []))
            print("scans:", len(out.get("scans") or []))
        except Exception as e:
            import traceback
            traceback.print_exc()

asyncio.run(main())
