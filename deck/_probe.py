import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import async_session
    from app.modules.users.models import User
    from app.modules.channels.models import Channel
    from app.modules.analytics.service import get_overview
    from sqlalchemy import select

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == "deck.demo@sayvors.com"))).scalar_one()
        print("user id:", u.id, "tenant_id:", u.tenant_id, "onboarded:", u.onboarded)
        chans = (await db.execute(select(Channel).where(Channel.user_id == u.id))).scalars().all()
        for c in chans:
            print("  channel:", c.id, c.platform, c.status, repr(c.display_name))
        try:
            ov = await get_overview(db, u.id, None, 30)
            print("overview total_reviews:", ov.get("total_reviews"), "avg_rating:", ov.get("avg_rating"))
        except Exception as e:
            print("overview error:", repr(e))
asyncio.run(main())