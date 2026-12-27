"""Move the demo WhatsApp conversation to 'now' so the 24h window is open."""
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
        wa = (await c.execute(text(
            "select id from channels where user_id=:t and platform='whatsapp'"
        ), {"t": TENANT})).scalar_one_or_none()
        if wa is None:
            print("no whatsapp channel")
            return
        rows = (await c.execute(text(
            "select id from channel_messages where channel_id=:c order by created_at"
        ), {"c": wa})).scalars().all()
        start = now - timedelta(minutes=40)
        for i, mid in enumerate(rows):
            await c.execute(text("update channel_messages set created_at=:ts where id=:i"),
                            {"ts": start + timedelta(minutes=3 * i), "i": mid})
        last = start + timedelta(minutes=3 * max(0, len(rows) - 1))
        await c.execute(text(
            "update channel_threads set last_message_at=:ts, updated_at=:ts where channel_id=:c"
        ), {"ts": last, "c": wa})
        print(f"moved {len(rows)} messages; last at {last.isoformat()}")


if __name__ == "__main__":
    asyncio.run(main())
