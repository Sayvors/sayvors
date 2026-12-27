import asyncio, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"


async def main():
    from app.database import engine
    from sqlalchemy import text
    now = datetime.now(timezone.utc)
    async with engine.begin() as c:
        r = await c.execute(text(
            "update guard_states set last_error=null, consecutive_failures=0, "
            "last_checked_at=:lc, next_check_at=:nc where tenant_id=:t"
        ), {"t": TENANT, "lc": now - timedelta(hours=2), "nc": now + timedelta(hours=22)})
        print("cleared guard states:", r.rowcount)
    from app.database import engine as eng
    await eng.dispose()

asyncio.run(main())
