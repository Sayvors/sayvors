import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"

async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        print("channels:")
        for r in (await c.execute(text("select id, display_name from channels where user_id=:t and platform='google_reviews'"), {"t": TENANT})).all():
            print("  ", r)
        print("guard_states:", (await c.execute(text("select count(*) from guard_states where tenant_id=:t"), {"t": TENANT})).scalar())
        print("guard_changes:", (await c.execute(text("select channel_id, field, label from guard_changes where tenant_id=:t"), {"t": TENANT})).all())
        print("tickets:")
        for r in (await c.execute(text("select id, subject, severity, status, created_at, sla_due_at from tickets where tenant_id=:t"), {"t": TENANT})).all():
            print("  ", r)
        print("approvals:")
        for r in (await c.execute(text("select id, kind, status, idempotency_key from mcp_approval_requests where tenant_id=:t"), {"t": TENANT})).all():
            print("  ", r)

asyncio.run(main())
