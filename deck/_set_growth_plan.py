import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
EMAIL = "deck.demo@sayvors.com"

async def main():
    from app.database import async_session
    from app.modules.users.models import User
    from app.modules.billing.models import Plan, TenantSubscription
    from sqlalchemy import select
    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
        growth = (await db.execute(select(Plan).where(Plan.slug == "growth"))).scalar_one()
        sub = (await db.execute(select(TenantSubscription).where(TenantSubscription.tenant_id == u.id))).scalar_one_or_none()
        u.plan = "growth"
        if sub is None:
            db.add(TenantSubscription(tenant_id=u.id, plan_id=growth.id, status="active", granted_by="deck-seed"))
        else:
            sub.plan_id = growth.id
            sub.status = "active"
            sub.granted_until = None
        await db.commit()
        print("demo plan -> growth")

asyncio.run(main())
