import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import async_session
    from app.modules.users.models import User
    from app.modules.channels.models import Channel, ReviewReply
    from sqlalchemy import select

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == "deck.demo@sayvors.com"))).scalar_one()
        chans = (await db.execute(select(Channel).where(Channel.user_id == u.id))).scalars().all()
        names = {c.id: c.display_name for c in chans}
        rows = (await db.execute(select(ReviewReply).where(
            ReviewReply.channel_id.in_(list(names)), ReviewReply.status == "pending_approval"
        ))).scalars().all()
        print("pending drafts:", len(rows))
        for r in rows:
            print(f"  {r.rating}* {r.reviewer_name} @ {names.get(r.channel_id)} :: {r.review_text[:60]}")

asyncio.run(main())
