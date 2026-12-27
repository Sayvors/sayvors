"""Seed a sample CONNECTED WhatsApp (Meta) number for the demo user."""
import asyncio, sys, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"
PHONE = "+966 55 000 0001"
PHONE_ID = "900000000000001"
WABA_ID = "900000000000100"


async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        tenant = (await c.execute(text("select id from users where email=:e"), {"e": EMAIL})).scalar_one()
        conn_id = (await c.execute(
            text("select id from meta_connections where tenant_id=:t and provider='whatsapp'"), {"t": tenant}
        )).scalar_one_or_none()
        if conn_id is None:
            conn_id = str(uuid.uuid4())
            await c.execute(
                text("insert into meta_connections (id, tenant_id, provider, connection_type, status, scopes, metadata, created_at, updated_at) "
                     "values (:id,:t,'whatsapp'::meta_provider,'oauth','active'::meta_connection_status,'[]'::json,'{}'::json,now(),now())"),
                {"id": conn_id, "t": tenant},
            )
            print("created meta_connection", conn_id)
        else:
            await c.execute(text("update meta_connections set connection_type='oauth', status='active' where id=:i"), {"i": conn_id})
            print("updated existing meta_connection", conn_id)

        waba_id = (await c.execute(
            text("select id from meta_assets where tenant_id=:t and provider='whatsapp' and asset_type='waba'"), {"t": tenant}
        )).scalar_one_or_none()
        if waba_id is None:
            waba_id = str(uuid.uuid4())
            await c.execute(
                text("insert into meta_assets (id, tenant_id, connection_id, provider, asset_type, external_asset_id, name, active, status, metadata, created_at, updated_at) "
                     "values (:id,:t,:c,'whatsapp'::meta_provider,'waba'::meta_asset_type,:ext,:name,true,'connected','{}'::json,now(),now())"),
                {"id": waba_id, "t": tenant, "c": conn_id, "ext": WABA_ID, "name": "Saffron & Co. WABA"},
            )
        phone_id = (await c.execute(
            text("select id from meta_assets where tenant_id=:t and provider='whatsapp' and asset_type='phone_number'"), {"t": tenant}
        )).scalar_one_or_none()
        if phone_id is None:
            await c.execute(
                text("insert into meta_assets (id, tenant_id, connection_id, provider, asset_type, external_asset_id, parent_asset_id, name, phone, active, status, metadata, created_at, updated_at) "
                     "values (:id,:t,:c,'whatsapp'::meta_provider,'phone_number'::meta_asset_type,:ext,:p,:name,:ph,true,'connected','{}'::json,now(),now())"),
                {"id": str(uuid.uuid4()), "t": tenant, "c": conn_id, "ext": PHONE_ID, "p": waba_id, "name": "Saffron & Co. — Riyadh", "ph": PHONE},
            )
        else:
            await c.execute(
                text("update meta_assets set active=true, phone=:ph, name=:name, connection_id=:c, external_asset_id=:ext where id=:i"),
                {"ph": PHONE, "name": "Saffron & Co. — Riyadh", "c": conn_id, "ext": PHONE_ID, "i": phone_id},
            )
        print("whatsapp connection seeded for", tenant)


if __name__ == "__main__":
    asyncio.run(main())
