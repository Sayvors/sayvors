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
        ent = (await db.execute(select(Plan).where(Plan.slug == "enterprise"))).scalar_one()
        sub = (await db.execute(select(TenantSubscription).where(TenantSubscription.tenant_id == u.id))).scalar_one()
        u.plan = "enterprise"
        sub.plan_id = ent.id
        sub.status = "active"
        sub.granted_until = None
        sub.features_override = {}
        await db.commit()
        print("demo plan -> enterprise (no overrides)")

asyncio.run(main())
