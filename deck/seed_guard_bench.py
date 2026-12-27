"""Seed Guard brand-protection + benchmark peer rows for the deck demo user.

Uses raw SQL over only the columns that exist in the running local DB (the DB
is behind HEAD, so ORM queries that select newer columns would fail).
Idempotent.
"""
import asyncio
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

DEMO_EMAIL = "deck.demo@sayvors.com"
BRAND = "Saffron & Co."


def now():
    return datetime.now(timezone.utc)


async def main():
    from app.database import engine
    from sqlalchemy import text

    async with engine.begin() as c:
        uid = (await c.execute(text("select id from users where email=:e"), {"e": DEMO_EMAIL})).scalar_one()
        print("user:", uid)

        # ── ensure brand ──
        brand_id = (await c.execute(text("select id from guard_brands where tenant_id=:t"), {"t": uid})).scalar_one_or_none()
        if brand_id is None:
            brand_id = str(uuid.uuid4())
            await c.execute(
                text(
                    "insert into guard_brands (id, tenant_id, name, normalized_name, region_code, radius_meters, "
                    "official_domains, approved_domains, website_scan_enabled, region_codes, alert_email, scan_enabled, "
                    "scan_interval_hours, last_scan_at, next_scan_at, consecutive_failures, created_at, updated_at) "
                    "values (:id,:t,:n,:nn,'SA',15000,'[\"saffronco.example\"]','[]',true,'[]',:em,true,12,:ls,:ns,0,:now,:now)"
                ),
                {"id": brand_id, "t": uid, "n": BRAND, "nn": "saffron co", "em": DEMO_EMAIL,
                 "ls": now() - timedelta(hours=2), "ns": now() + timedelta(hours=10), "now": now()},
            )
            print("created brand", brand_id)
        else:
            await c.execute(
                text("update guard_brands set name=:n, normalized_name=:nn, official_domains='[\"saffronco.example\"]', "
                     "alert_email=:em, scan_enabled=true, website_scan_enabled=true, last_scan_at=:ls, next_scan_at=:ns "
                     "where id=:id"),
                {"n": BRAND, "nn": "saffron co", "em": DEMO_EMAIL,
                 "ls": now() - timedelta(hours=2), "ns": now() + timedelta(hours=10), "id": brand_id},
            )
            print("updated brand", brand_id)

        # keywords
        for kw, norm, lang in [("Saffron & Co.", "saffron co", "en"), ("Saffron and Co", "saffron and co", "en"), ("زعفران وشركاه", "زعفران وشركاه", "ar")]:
            exists = (await c.execute(
                text("select id from guard_brand_keywords where brand_id=:b and keyword=:k"), {"b": brand_id, "k": kw}
            )).scalar_one_or_none()
            if not exists:
                await c.execute(
                    text("insert into guard_brand_keywords (id, brand_id, keyword, normalized_keyword, language, enabled, created_at) "
                         "values (:id,:b,:k,:nk,:lang,true,:now)"),
                    {"id": str(uuid.uuid4()), "b": brand_id, "k": kw, "nk": norm, "lang": lang, "now": now()},
                )
        print("keywords ensured")

        # whitelist rows for the 3 official branches
        chans = (await c.execute(
            text("select id, display_name, listing_key from channels where user_id=:t and platform='google_reviews'"), {"t": uid}
        )).all()
        for cid, name, lk in chans:
            exists = (await c.execute(
                text("select id from guard_whitelist_locations where brand_id=:b and place_id=:p"), {"b": brand_id, "p": lk or cid}
            )).scalar_one_or_none()
            if not exists:
                await c.execute(
                    text("insert into guard_whitelist_locations (id, brand_id, channel_id, place_id, official_name, source, is_active, created_at, updated_at) "
                         "values (:id,:b,:c,:p,:n,'google_channel',true,:now,:now)"),
                    {"id": str(uuid.uuid4()), "b": brand_id, "c": cid, "p": lk or cid, "n": name, "now": now()},
                )
        print("whitelist ensured:", len(chans))

        # scan record
        scan_id = str(uuid.uuid4())
        await c.execute(
            text("insert into guard_brand_scans (id, tenant_id, brand_id, source, status, queries, candidates, "
                 "alerts_created, alerts, website_queries, website_candidates, website_review, candidate_log, created_at) "
                 "values (:id,:t,:b,'scheduled','ok',4,12,2,'[]',3,5,'[]','{}',:now)"),
            {"id": scan_id, "t": uid, "b": brand_id, "now": now() - timedelta(hours=2)},
        )

        # alerts (FAKE_LISTING + LOOKALIKE_DOMAIN)
        async def ensure_alert(atype, place_id, listing, address, maps, detected, expected, kw, severity="high", conf=0.9):
            exists = (await c.execute(
                text("select id from guard_alerts where brand_id=:b and alert_type=:a and status in ('OPEN','REPORTED')"),
                {"b": brand_id, "a": atype},
            )).scalar_one_or_none()
            if exists:
                return
            await c.execute(
                text("insert into guard_alerts (id, tenant_id, brand_id, alert_type, status, place_id, listing_name, address, "
                     "google_maps_uri, detected_value, expected_value, severity, confidence, source, source_keyword, scan_id, "
                     "first_seen_at, last_seen_at, alerted_at, created_at, updated_at) "
                     "values (:id,:t,:b,:a,'OPEN',:p,:ln,:ad,:gm,cast(:dv as jsonb),cast(:ev as jsonb),:sev,:conf,'scheduled',:kw,:s,:now,:now,:now,:now,:now)"),
                {"id": str(uuid.uuid4()), "t": uid, "b": brand_id, "a": atype, "p": place_id, "ln": listing, "ad": address,
                 "gm": maps, "dv": json.dumps(detected), "ev": json.dumps(expected), "sev": severity, "conf": conf,
                 "kw": kw, "s": scan_id, "now": now() - timedelta(hours=2)},
            )

        await ensure_alert(
            "FAKE_LISTING", "ChIJdeckfake000001", "Saffron & Co. — Delivery (unofficial)",
            "King Fahd Rd, Riyadh", "https://maps.google.com/?cid=1000000000000000001",
            {"name": "Saffron & Co. — Delivery", "phone": "+966500009999", "reason": "brand name, unrecognized place id"},
            {"name": BRAND, "official_domains": ["saffronco.example"]}, "Saffron & Co.",
        )
        await ensure_alert(
            "LOOKALIKE_DOMAIN", "domainalert:saffronco-offers.example", "saffronco-offers.example",
            None, None,
            {"domain": "saffronco-offers.example", "url": "https://saffronco-offers.example",
             "rules": ["brand_in_domain", "newly_registered_domain"], "severity_band": "high"},
            {"official_domains": ["saffronco.example"]}, "Saffron & Co.", conf=0.88,
        )
        print("alerts ensured")

        # ── benchmark peer ──
        peer_place = "ChIJdeckpeer000001"
        exists = (await c.execute(
            text("select id from benchmark_places where tenant_id=:t and place_id=:p"), {"t": uid, "p": peer_place}
        )).scalar_one_or_none()
        if not exists:
            pid = str(uuid.uuid4())
            await c.execute(
                text("insert into benchmark_places (id, tenant_id, place_id, label, in_heatmap, in_bench_set, name, address, "
                     "types, rating, review_count, latitude, longitude, reviews, fetched_at, created_at, updated_at, "
                     "reviews_per_score, review_topics) "
                     "values (:id,:t,:p,:label,true,true,'Dune Grill','Olaya St, Riyadh',cast(:types as jsonb),4.1,612,"
                     "24.694,46.685,'[]',:f,:now,:now,cast(:rps as jsonb),cast(:rt as jsonb))"),
                {"id": pid, "t": uid, "p": peer_place, "label": "Dune Grill (competitor)",
                 "types": json.dumps(["restaurant"]), "f": now() - timedelta(hours=3), "now": now(),
                 "rps": json.dumps({"1": 45, "2": 30, "3": 70, "4": 150, "5": 317}),
                 "rt": json.dumps([{"name": "service", "count": 120}, {"name": "quality", "count": 98}])},
            )
            await c.execute(
                text("insert into benchmark_snapshots (id, place_id, tenant_id, rating, review_count, reviews, fetched_at) "
                     "values (:id,:p,:t,4.1,612,'[]',:f)"),
                {"id": str(uuid.uuid4()), "p": pid, "t": uid, "f": now() - timedelta(hours=3)},
            )
            print("seeded benchmark peer")
        else:
            print("benchmark peer exists")

    print("guard+bench seed done")


if __name__ == "__main__":
    asyncio.run(main())