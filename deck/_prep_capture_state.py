"""Prep demo state before captures: clean brand-scan pollution, pause next
brand scan, clear guard last_error, and re-time tickets (one overdue, one on time)."""
import asyncio, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"
KEEP_FAKE = "Saffron & Co. \u2014 Delivery (unofficial)"
KEEP_SITE = "saffronco-offers.example"


async def main():
    from app.database import engine
    from sqlalchemy import text
    now = datetime.now(timezone.utc)
    async with engine.begin() as c:
        # 1) brand scan clean-up: keep only the two fictional alerts, drop the
        #    real-world scan alerts and their scan row; push next scan far out.
        rows = (await c.execute(text(
            "select id, listing_name from guard_alerts where tenant_id=:t"
        ), {"t": TENANT})).all()
        for aid, name in rows:
            if name not in (KEEP_FAKE, KEEP_SITE):
                await c.execute(text("delete from guard_alerts where id=:i"), {"i": aid})
        scans = (await c.execute(text(
            "select id, alerts_created from guard_brand_scans where tenant_id=:t"
        ), {"t": TENANT})).all()
        for sid, n in scans:
            if (n or 0) != 2:
                await c.execute(text("delete from guard_brand_scans where id=:i"), {"i": sid})
        await c.execute(text(
            "update guard_brands set scan_enabled=true, next_scan_at=:n where tenant_id=:t"
        ), {"n": now + timedelta(days=10), "t": TENANT})
        print("brand cleaned; next scan", (now + timedelta(days=10)).isoformat())

        # 2) guard states healthy + next check far out
        await c.execute(text(
            "update guard_states set last_error=null, consecutive_failures=0, "
            "last_checked_at=:lc, next_check_at=:nc where tenant_id=:t"
        ), {"t": TENANT, "lc": now - timedelta(hours=2), "nc": now + timedelta(hours=10)})
        print("guard states cleaned")

        # 3) tickets: one overdue (critical, opened 8h ago, 60m SLA) and one
        #    on time (high, opened 30m ago, 4h SLA -> due in 3.5h)
        t1 = (await c.execute(text(
            "select id from tickets where tenant_id=:t and source_ref='deck-demo-ticket-overdue'"
        ), {"t": TENANT})).scalar()
        t2 = (await c.execute(text(
            "select id from tickets where tenant_id=:t and source_ref='deck-demo-ticket-ontime'"
        ), {"t": TENANT})).scalar()
        if t1:
            await c.execute(text(
                "update tickets set created_at=:ca, sla_due_at=:sd, status='open', first_response_at=null where id=:i"
            ), {"ca": now - timedelta(hours=8), "sd": now - timedelta(hours=7), "i": t1})
        if t2:
            await c.execute(text(
                "update tickets set created_at=:ca, sla_due_at=:sd, status='open', first_response_at=null where id=:i"
            ), {"ca": now - timedelta(minutes=30), "sd": now + timedelta(hours=3, minutes=30), "i": t2})
        print("tickets refreshed: overdue 7h / due in 3h30m")
    from app.database import engine as eng
    await eng.dispose()

asyncio.run(main())
