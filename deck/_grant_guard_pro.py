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
        pro = (await db.execute(select(Plan).where(Plan.slug == "pro"))).scalar_one()
        sub = (await db.execute(select(TenantSubscription).where(TenantSubscription.tenant_id == u.id))).scalar_one()
        u.plan = "pro"
        sub.plan_id = pro.id
        sub.status = "active"
        fo = dict(sub.features_override or {})
        fo["guard"] = True
        sub.features_override = fo
        await db.commit()
        print("demo back on pro with features_override:", sub.features_override)

asyncio.run(main())
