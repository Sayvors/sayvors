import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import async_session
    from app.modules.users.models import User
    from app.modules.channels.models import Channel
    from app.modules.analytics.models import ReviewInsight
    from sqlalchemy import select, func

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == "deck.demo@sayvors.com"))).scalar_one()
        chans = (await db.execute(select(Channel).where(Channel.user_id == u.id))).scalars().all()
        for c in chans:
            r = (await db.execute(select(func.count(), func.avg(ReviewInsight.rating)).where(ReviewInsight.channel_id == c.id))).one()
            print(c.platform, c.display_name, "reviews", r[0], "avg", round(float(r[1] or 0), 2))

asyncio.run(main())
