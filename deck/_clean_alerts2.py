import asyncio, sys, uuid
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
        rows = (await c.execute(text(
            "select id, alert_type, listing_name from guard_alerts where tenant_id=:t"
        ), {"t": TENANT})).all()
        print("before:", rows)
        for aid, atype, name in rows:
            if name not in (KEEP_FAKE, KEEP_SITE):
                await c.execute(text("delete from guard_alerts where id=:i"), {"i": aid})
                print("deleted real-world alert:", atype, name)
        # also drop scan records that have alerts_created != 2 (the live scan)
        scans = (await c.execute(text(
            "select id, alerts_created from guard_brand_scans where tenant_id=:t"
        ), {"t": TENANT})).all()
        for sid, n in scans:
            if (n or 0) != 2:
                await c.execute(text("delete from guard_brand_scans where id=:i"), {"i": sid})
                print("deleted scan", sid, n)
        # re-add the two fictional alerts if they were removed
        exists_fake = (await c.execute(text(
            "select 1 from guard_alerts where tenant_id=:t and alert_type='FAKE_LISTING' and status in ('OPEN','REPORTED')"
        ), {"t": TENANT})).scalar()
        if not exists_fake:
            brand_id = (await c.execute(text("select id from guard_brands where tenant_id=:t"), {"t": TENANT})).scalar_one()
            scan_id = (await c.execute(text("select id from guard_brand_scans where tenant_id=:t limit 1"), {"t": TENANT})).scalar()
            await c.execute(text(
                "insert into guard_alerts (id, tenant_id, brand_id, alert_type, status, place_id, listing_name, address, "
                "google_maps_uri, detected_value, expected_value, severity, confidence, source, source_keyword, scan_id, "
                "first_seen_at, last_seen_at, alerted_at, created_at, updated_at) "
                "values (:id,:t,:b,'FAKE_LISTING','OPEN','ChIJdeckfake000001',:ln,:ad,:gm,cast(:dv as jsonb),cast(:ev as jsonb),"
                "'high',0.92,'scheduled',:kw,:s,:now,:now,:now,:now,:now)"
            ), {"id": str(uuid.uuid4()), "t": TENANT, "b": brand_id, "ln": KEEP_FAKE,
                "ad": "King Fahd Rd, Riyadh", "gm": "https://maps.google.com/?cid=1000000000000000001",
                "dv": '{"name": "Saffron & Co. — Delivery", "phone": "+966500009999"}',
                "ev": '{"name": "Saffron & Co.", "official_domains": ["saffronco.example"]}',
                "kw": "Saffron & Co.", "s": scan_id, "now": now - timedelta(hours=2)})
            print("re-added fictional fake listing")
        exists_site = (await c.execute(text(
            "select 1 from guard_alerts where tenant_id=:t and alert_type='LOOKALIKE_DOMAIN' and status in ('OPEN','REPORTED')"
        ), {"t": TENANT})).scalar()
        if not exists_site:
            brand_id = (await c.execute(text("select id from guard_brands where tenant_id=:t"), {"t": TENANT})).scalar_one()
            scan_id = (await c.execute(text("select id from guard_brand_scans where tenant_id=:t limit 1"), {"t": TENANT})).scalar()
            await c.execute(text(
                "insert into guard_alerts (id, tenant_id, brand_id, alert_type, status, place_id, listing_name, address, "
                "detected_value, expected_value, severity, confidence, source, source_keyword, scan_id, "
                "first_seen_at, last_seen_at, alerted_at, created_at, updated_at) "
                "values (:id,:t,:b,'LOOKALIKE_DOMAIN','OPEN','domainalert:saffronco-offers.example',:ln,null,"
                "cast(:dv as jsonb),cast(:ev as jsonb),'high',0.88,'scheduled',:kw,:s,:now,:now,:now,:now,:now)"
            ), {"id": str(uuid.uuid4()), "t": TENANT, "b": brand_id, "ln": KEEP_SITE,
                "dv": '{"domain": "saffronco-offers.example", "url": "https://saffronco-offers.example", "rules": ["brand_in_domain", "newly_registered_domain"], "severity_band": "high"}',
                "ev": '{"official_domains": ["saffronco.example"]}',
                "kw": "Saffron & Co.", "s": scan_id, "now": now - timedelta(hours=2)})
            print("re-added fictional lookalike domain")
        rows = (await c.execute(text("select alert_type, listing_name from guard_alerts where tenant_id=:t"), {"t": TENANT})).all()
        print("after:", rows)

asyncio.run(main())
