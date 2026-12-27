"""Seed healthy Guard Monitoring state (snapshots + change history) for demo."""
import asyncio, json, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

EMAIL = "deck.demo@sayvors.com"


def now():
    return datetime.now(timezone.utc)


async def main():
    from app.database import engine
    from sqlalchemy import text
    async with engine.begin() as c:
        uid = (await c.execute(text("select id from users where email=:e"), {"e": EMAIL})).scalar_one()
        chans = (await c.execute(
            text("select id, display_name, listing_key from channels where user_id=:t and platform='google_reviews' order by display_name"),
            {"t": uid},
        )).all()
        for cid, name, lk in chans:
            state_id = (await c.execute(
                text("select id from guard_states where channel_id=:c"), {"c": cid}
            )).scalar_one_or_none()
            fields = {
                "title": name,
                "phone_primary": "+966 11 000 0000",
                "website": "https://saffronco.example",
                "primary_category": "Restaurant",
                "address_lines": ["King Fahd Rd"],
                "locality": "Riyadh",
                "region_code": "SA",
                "open_status": "OPEN",
            }
            perf = {
                "available": True,
                "fetched_at": (now() - timedelta(hours=2)).isoformat(),
                "window_days": 7,
                "totals": {
                    "impressions_maps": 4820,
                    "impressions_search": 1260,
                    "website_clicks": 318,
                    "calls": 96,
                    "directions": 214,
                },
            }
            if state_id is None:
                state_id = str(uuid.uuid4())
                await c.execute(
                    text(
                        "insert into guard_states (id, tenant_id, channel_id, location_id, monitor_enabled, fields, "
                        "performance, last_checked_at, next_check_at, last_changed_at, last_error, consecutive_failures, "
                        "created_at, updated_at) values (:id,:t,:c,:loc,true,cast(:f as jsonb),cast(:p as jsonb),"
                        ":lc,:nc,:lch,null,0,:now,:now)"
                    ),
                    {"id": state_id, "t": uid, "c": cid, "loc": lk or cid,
                     "f": json.dumps(fields), "p": json.dumps(perf),
                     "lc": now() - timedelta(hours=2), "nc": now() + timedelta(hours=10),
                     "lch": now() - timedelta(days=1), "now": now()},
                )
                print("created guard state for", name)
            else:
                await c.execute(
                    text(
                        "update guard_states set monitor_enabled=true, fields=cast(:f as jsonb), "
                        "performance=cast(:p as jsonb), last_checked_at=:lc, next_check_at=:nc, "
                        "last_changed_at=:lch, last_error=null, consecutive_failures=0 where id=:id"
                    ),
                    {"f": json.dumps(fields), "p": json.dumps(perf),
                     "lc": now() - timedelta(hours=2), "nc": now() + timedelta(hours=10),
                     "lch": now() - timedelta(days=1), "id": state_id},
                )
                print("updated guard state for", name)

            # One or two recorded change rows (a field edit Google applied).
            existing = (await c.execute(
                text("select count(*) from guard_changes where channel_id=:c"), {"c": cid}
            )).scalar_one()
            if existing == 0:
                await c.execute(
                    text(
                        "insert into guard_changes (id, tenant_id, channel_id, location_id, field, label, "
                        "old_value, new_value, source, detected_at, created_at) values "
                        "(:id,:t,:c,:loc,'phone_primary','Phone',cast(:old as jsonb),cast(:new as jsonb),"
                        "'scheduled',:det,:now)"
                    ),
                    {"id": str(uuid.uuid4()), "t": uid, "c": cid, "loc": lk or cid,
                     "old": json.dumps("+966 11 000 0000"), "new": json.dumps("+966 50 111 2233"),
                     "det": now() - timedelta(days=1), "now": now()},
                )
                await c.execute(
                    text(
                        "insert into guard_changes (id, tenant_id, channel_id, location_id, field, label, "
                        "old_value, new_value, source, detected_at, acknowledged_at, created_at) values "
                        "(:id,:t,:c,:loc,'website','Website',cast(:old as jsonb),cast(:new as jsonb),"
                        "'scheduled',:det,:ack,:now)"
                    ),
                    {"id": str(uuid.uuid4()), "t": uid, "c": cid, "loc": lk or cid,
                     "old": json.dumps("https://saffronco.example"), "new": json.dumps("https://promo.example/x"),
                     "det": now() - timedelta(days=3), "ack": now() - timedelta(days=3, hours=-1), "now": now()},
                )
                print("  seeded guard changes for", name)

    print("guard monitoring seed done")


if __name__ == "__main__":
    asyncio.run(main())
