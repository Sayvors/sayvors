"""The central facts store and the `get_business_facts` tool.

One row per tenant, built from the same sources the reply used to query one by
one. The interesting part is hours: several locations, some sharing a
schedule, some not — the assistant must be able to say that in one sentence.
"""
import json

import pytest

from app.modules.profile.facts_store import (
    build_facts,
    compress_schedule,
    get_facts,
    normalise_schedule,
    rebuild_facts,
    render_locations,
)
from app.modules.profile.facts_tool import (
    detect_topics,
    is_information_request,
    render_topic,
    run_facts_tool,
)

TENANT = "facts-tenant-1"
WEEKDAY = {
    "Monday": {"open": "09:00", "close": "17:00"},
    "Tuesday": {"open": "09:00", "close": "17:00"},
    "Wednesday": {"open": "09:00", "close": "17:00"},
    "Thursday": {"open": "09:00", "close": "17:00"},
    "Friday": {"closed": True},
    "Saturday": {"open": "09:00", "close": "17:00"},
    "Sunday": {"open": "09:00", "close": "17:00"},
}
LATE = {day: {"open": "10:00", "close": "22:00"} for day in (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)}


async def _seed(db, *, late_branch: bool = True, locations: bool = True, legacy: bool = False):
    from app.modules.channels.models import BusinessService, Channel
    from app.modules.channels.meta.models import MetaAsset, MetaConnection
    from app.modules.locations.models import LocationProfile
    from app.modules.team.models import TeamMember, TeamRole
    from app.modules.users.models import User

    db.add(User(
        id=TENANT, email="facts@example.com", first_name="Shah", last_name="Khan",
        password_hash="x", email_verified=True,
        business_name="Sayvors", business_type="Software services",
        business_description="We build websites and software.",
        business_sells="Websites, e-commerce, mobile apps",
        business_doesnt_sell="Hardware",
    ))
    channel = Channel(
        id="facts-channel", user_id=TENANT, platform="whatsapp",
        platform_user_id="facts-phone", display_name="Sayvors", status="active",
    )
    db.add(channel)
    db.add_all([
        BusinessService(id="facts-svc-1", channel_id=channel.id, name="Websites", is_offered=True, declared=True),
        BusinessService(id="facts-svc-2", channel_id=channel.id, name="SEO", is_offered=False, declared=True),
    ])
    role = TeamRole(id="facts-role", tenant_id=TENANT, name="Founder", is_system=True, permissions=[])
    member = User(
        id="facts-member", email="syab@example.com", first_name="Syed",
        last_name="Syab", password_hash="x", email_verified=True,
    )
    db.add_all([role, member])
    await db.flush()
    db.add(TeamMember(
        id="facts-tm", tenant_id=TENANT, user_id=member.id,
        email="syab@example.com", role_id=role.id, status="active",
    ))

    if locations:
        specs = [
            ("loc-a", "Al-Malaz", "Riyadh", WEEKDAY),
            ("loc-b", "Olaya", "Riyadh", WEEKDAY),
            ("loc-c", "Dammam", "Dammam", LATE if late_branch else WEEKDAY),
        ]
        for listing_id, name, address, schedule in specs:
            db.add(LocationProfile(
                id=f"facts-{listing_id}", user_id=TENANT, listing_id=listing_id,
                hours={"regular": schedule},
            ))
            db.add(Channel(
                id=f"facts-conn-{listing_id}", user_id=TENANT,
                platform="google_reviews", platform_user_id=f"acct-{listing_id}",
                display_name=name, status="active", listing_key=listing_id,
                metadata_json=json.dumps({
                    "location_id": listing_id, "address": address,
                }),
            ))

    conn = MetaConnection(
        id="facts-meta-conn", tenant_id=TENANT, provider="whatsapp",
        status="active", access_token_encrypted="enc",
    )
    db.add(conn)
    await db.flush()
    db.add(MetaAsset(
        id="facts-asset", tenant_id=TENANT, connection_id=conn.id,
        provider="whatsapp", asset_type="phone_number",
        external_asset_id="facts-phone", active=True, phone="+1555", status="connected",
        asset_metadata={"business_profile": {
            "address": "Al-Malaz, Riyadh",
            "websites": ["https://sayvors.com"],
            "email": "it@sayvors.com",
            **({"hours": {"mon": [{"start": "09:00", "end": "17:00"}],
                          "fri": []}} if legacy else {}),
        }},
    ))
    await db.commit()
    return channel


def test_compress_groups_consecutive_days():
    assert compress_schedule(normalise_schedule({"regular": WEEKDAY})) == (
        "Mon–Thu 09:00–17:00, Fri closed, Sat–Sun 09:00–17:00"
    )


def test_all_day_hours_say_open_24_hours():
    schedule = normalise_schedule({"regular": {
        "Monday": {"open": "00:00", "close": "00:00", "all_day": True},
        "Tuesday": {"open": "00:00", "close": "24:00"},
        "Wednesday": {"closed": True},
    }})
    assert schedule["mon"] == "open 24 hours"
    assert schedule["tue"] == "open 24 hours"
    assert schedule["wed"] == "closed"


def test_three_locations_two_schedules_are_listed_per_branch():
    locations = [
        {"name": "Al-Malaz", "address": "Riyadh", "schedule": "Mon–Thu 09:00–17:00"},
        {"name": "Olaya", "address": "Riyadh", "schedule": "Mon–Thu 09:00–17:00"},
        {"name": "Dammam", "address": "Dammam", "schedule": "Mon–Sun 10:00–22:00"},
    ]
    text = render_locations(locations)
    assert text.startswith("We have 3 locations:")
    assert "- Al-Malaz (Riyadh): Mon–Thu 09:00–17:00" in text
    assert "- Dammam: Mon–Sun 10:00–22:00" in text


def test_identical_schedules_collapse_to_all_locations():
    same = [
        {"name": "Al-Malaz", "address": "Riyadh", "schedule": "Mon–Sun 09:00–17:00"},
        {"name": "Olaya", "address": "Riyadh", "schedule": "Mon–Sun 09:00–17:00"},
    ]
    text = render_locations(same)
    assert text.startswith("All 2 locations")
    assert "Mon–Sun 09:00–17:00" in text


@pytest.mark.asyncio
async def test_build_facts_collects_every_source(db):
    await _seed(db)

    facts = await build_facts(db, TENANT)

    assert facts["business"]["name"] == "Sayvors"
    assert facts["business"]["owner"] == "Shah Khan"
    assert facts["contact"]["websites"] == ["https://sayvors.com"]
    assert facts["services"]["offered"] == ["Websites"]
    assert facts["services"]["not_offered"] == ["SEO"]
    assert facts["team"] == [{"name": "Syed Syab", "role": "Founder"}]
    assert len(facts["locations"]) == 3


@pytest.mark.asyncio
async def test_facts_fall_back_to_connected_google_channels(db):
    """Connected listings ground facts even before profile setup."""
    from app.modules.channels.models import Channel
    from app.modules.users.models import User

    tenant = "facts-channel-only-1"
    db.add(
        User(
            id=tenant,
            email="channel-only@example.com",
            first_name="Omar",
            last_name="Ali",
            password_hash="x",
            email_verified=True,
        )
    )
    db.add_all(
        [
            Channel(
                id="facts-g-ch-1",
                user_id=tenant,
                platform="google_reviews",
                platform_user_id="acct-g-1",
                display_name="Sayvors Malaz",
                status="active",
                listing_key="loc-g-1",
                metadata_json=json.dumps(
                    {
                        "location_id": "loc-g-1",
                        "account_name": "accounts/123",
                        "address": "Al-Malaz, Riyadh",
                        "phone": "+966 11 111 1111",
                        "website": "https://sayvors.example",
                        "hours": {"regular": WEEKDAY},
                    }
                ),
            ),
            Channel(
                id="facts-g-ch-2",
                user_id=tenant,
                platform="google_reviews",
                platform_user_id="acct-g-2",
                display_name="Sayvors Dammam",
                status="active",
                listing_key="loc-g-2",
                metadata_json=json.dumps(
                    {
                        "location_id": "loc-g-2",
                        "account_name": "Sayvors Group",
                    }
                ),
            ),
        ]
    )
    await db.commit()

    facts = await build_facts(db, tenant)

    assert facts["business"]["name"] == "Sayvors Group"
    assert len(facts["locations"]) == 2
    first = next(loc for loc in facts["locations"] if loc["listing_id"] == "loc-g-1")
    assert first["name"] == "Sayvors Malaz"
    assert first["address"] == "Al-Malaz, Riyadh"
    assert first["schedule"] == "Mon–Thu 09:00–17:00, Fri closed, Sat–Sun 09:00–17:00"
    assert facts["contact"]["address"] == "Al-Malaz, Riyadh"
    assert facts["contact"]["phone"] == "+966 11 111 1111"
    assert facts["contact"]["websites"] == ["https://sayvors.example"]
    assert "Sayvors Malaz (Al-Malaz, Riyadh)" in render_locations(facts["locations"])


@pytest.mark.asyncio
async def test_legacy_whatsapp_hours_become_a_location(db):
    await _seed(db, locations=False, legacy=True)

    facts = await build_facts(db, TENANT)

    assert len(facts["locations"]) == 1
    assert facts["locations"][0]["schedule"] == "Mon 09:00–17:00, Tue–Sun closed"
    # Rendering is what the assistant sees: it must contain the real hours.
    text = render_locations(facts["locations"])
    assert "09:00–17:00" in text


@pytest.mark.asyncio
async def test_google_live_hours_fill_missing_profile_hours(db):
    """The Hours tab shows Google's current values; the assistant must too.

    A branch with no saved hours is not "hours not set" when Google has a
    cached snapshot: the reply must contain the same hours the merchant sees.
    """
    import time

    from app.modules.channels.models import Channel
    from app.modules.locations import google_status
    from app.modules.locations.models import LocationProfile

    google_status.reset_process_state()
    try:
        await _seed(db)
        profile = await db.get(LocationProfile, "facts-loc-a")
        profile.hours = {}
        await db.commit()
        channel = await db.get(Channel, "facts-conn-loc-a")
        await google_status._cache_set(
            google_status._cache_key(channel, "loc-a"),
            {
                "ok": True,
                "sections": {},
                "current": {"hours.regular": LATE},
                "fetched_at": time.time(),
                "ttl": 300,
            },
        )

        facts = await build_facts(db, TENANT)

        al_malaz = next(
            loc for loc in facts["locations"] if loc["listing_id"] == "loc-a"
        )
        assert al_malaz["schedule"] == "Mon–Sun 10:00–22:00"
        assert "10:00–22:00" in render_locations(facts["locations"])
    finally:
        google_status.reset_process_state()


@pytest.mark.asyncio
async def test_missing_profile_hours_without_google_cache_stay_unset(db):
    """No saved hours and no cached snapshot: the honest answer is unchanged."""
    from app.modules.locations import google_status
    from app.modules.locations.models import LocationProfile

    google_status.reset_process_state()
    try:
        await _seed(db)
        profile = await db.get(LocationProfile, "facts-loc-a")
        profile.hours = {}
        await db.commit()

        facts = await build_facts(db, TENANT)

        al_malaz = next(
            loc for loc in facts["locations"] if loc["listing_id"] == "loc-a"
        )
        assert al_malaz["schedule"] == ""
        assert "- Al-Malaz (Riyadh): hours not set" in render_locations(
            facts["locations"]
        )
    finally:
        google_status.reset_process_state()


@pytest.mark.asyncio
async def test_location_facts_carry_contact_links_and_merchant_overrides(db):
    """Every branch field is present, with one documented precedence."""
    from app.modules.channels.models import Channel
    from app.modules.locations.models import (
        LocationBusinessOverride,
        LocationProfile,
    )

    await _seed(db)
    profile = await db.get(LocationProfile, "facts-loc-a")
    profile.description = "Profile description"
    profile.categories = {
        "primary": "Software company",
        "additional": ["Web design"],
    }
    profile.attributes = {"wheelchair_accessible": True}
    channel = await db.get(Channel, "facts-conn-loc-a")
    meta = json.loads(channel.metadata_json)
    meta.update({
        "phone": "+966 11 000 0000",
        "website": "https://branch.sayvors.com",
        "maps_url": "https://maps.google.com/?q=24.7,46.6",
        "description": "Google description",
        "hours": {
            "regular": WEEKDAY,
            "special": [
                {"date": "2026-12-10", "hours": "closed", "reason": "Holiday"}
            ],
            "more": [{"type": "Breakfast", "open": "08:00", "close": "10:00"}],
        },
    })
    channel.metadata_json = json.dumps(meta)
    db.add(LocationBusinessOverride(
        id="facts-override-a", user_id=TENANT, listing_id="loc-a",
        name="Al Malqa HQ", services=[{"label": "Consulting"}],
        hours={"regular": LATE},
        special_hours=[
            {"date": "2026-12-11", "hours": "10:00 - 14:00", "reason": "Event"}
        ],
    ))
    await db.commit()

    facts = await build_facts(db, TENANT)
    loc = next(l for l in facts["locations"] if l["listing_id"] == "loc-a")

    assert loc["name"] == "Al Malqa HQ"  # merchant override wins
    assert loc["phone"] == "+966 11 000 0000"
    assert loc["website"] == "https://branch.sayvors.com"
    assert loc["maps_url"] == "https://maps.google.com/?q=24.7,46.6"
    assert loc["description"] == "Profile description"  # profile before Google
    assert loc["schedule"] == "Mon–Sun 10:00–22:00"  # override hours
    assert loc["special_hours"] == [
        {"date": "2026-12-11", "hours": "10:00 - 14:00", "reason": "Event"}
    ]
    assert loc["services"] == [{"label": "Consulting"}]
    assert loc["attributes"] == {"wheelchair_accessible": True}

    locations_text = await run_facts_tool(db, TENANT, "locations")
    assert "Al Malqa HQ" in locations_text
    assert "phone: +966 11 000 0000" in locations_text
    assert "map: https://maps.google.com/?q=24.7,46.6" in locations_text
    assert "about: Profile description" in locations_text

    hours_text = await run_facts_tool(db, TENANT, "hours")
    assert "special: 2026-12-11 10:00 - 14:00 (Event)" in hours_text
    assert "more: Breakfast 08:00–10:00" in hours_text


@pytest.mark.asyncio
async def test_contact_facts_include_the_whatsapp_number(db):
    await _seed(db)

    facts = await build_facts(db, TENANT)

    assert facts["contact"]["whatsapp"] == "+1555"
    assert "WhatsApp: +1555" in await run_facts_tool(db, TENANT, "contact")


@pytest.mark.asyncio
async def test_facts_are_persisted_and_refreshed(db):
    await _seed(db)

    await rebuild_facts(db, TENANT)
    first = await get_facts(db, TENANT)
    assert first["business"]["name"] == "Sayvors"

    # A change in a source is picked up by a rebuild.
    from app.modules.users.models import User

    user = await db.get(User, TENANT)
    user.business_name = "Sayvors Labs"
    await db.commit()

    await rebuild_facts(db, TENANT)
    second = await get_facts(db, TENANT)
    assert second["business"]["name"] == "Sayvors Labs"


@pytest.mark.asyncio
async def test_missing_row_is_rebuilt_on_read(db):
    await _seed(db)
    facts = await get_facts(db, TENANT)
    assert facts["locations"]


@pytest.mark.asyncio
async def test_tool_topics(db):
    await _seed(db)

    hours = await run_facts_tool(db, TENANT, "hours")
    assert "Al-Malaz" in hours and "10:00–22:00" in hours

    website = await run_facts_tool(db, TENANT, "website")
    assert "https://sayvors.com" in website

    services = await run_facts_tool(db, TENANT, "services")
    assert "Websites" in services and "SEO" in services

    team = await run_facts_tool(db, TENANT, "team")
    assert "Shah Khan" in team and "Syed Syab (Founder)" in team

    assert await run_facts_tool(db, TENANT, "nonsense") == ""


def test_information_requests_are_not_urgency():
    assert is_information_request("give me business hours quick") is True
    assert is_information_request("What are your opening hours?") is True
    assert is_information_request("أعطني ساعات العمل") is True
    assert is_information_request("I need it urgent, this is blocking me") is False
    assert is_information_request("please quick") is False


def test_quick_fact_question_is_answered_not_escalated():
    text = "give me business hours quick"
    topics = detect_topics(text)
    fact_question = bool(topics) and is_information_request(text)
    assert "hours" in topics
    assert fact_question is True, "answer it; do not page a human"

    buying = "I need a website urgently, this is blocking me"
    assert is_information_request(buying) is False, "a buying request still pages"


def test_render_topic_aliases_are_accepted():
    facts = {"business": {"owner": "Shah Khan"}, "locations": []}
    assert render_topic(facts, "ceo") == "Owner: Shah Khan"
    assert render_topic(facts, "opening_hours") == ""


@pytest.mark.parametrize(
    "text,expected",
    [
        ("What are the business hours?", ["hours"]),
        ("Where are you located?", ["locations"]),
        ("Give me your website link", ["website"]),
        ("What services do you offer?", ["services"]),
        ("Who is your CEO?", ["team"]),
        ("Can I get your email?", ["contact"]),
        ("Can I get the map link?", ["locations", "website"]),
        ("What are your hours and where are you?", ["hours", "locations"]),
        ("I want to build an e-commerce store", []),
    ],
)
def test_topic_detection(text, expected):
    assert detect_topics(text) == expected


@pytest.mark.asyncio
async def test_facts_are_tenant_scoped(db):
    from app.modules.users.models import User

    await _seed(db)
    db.add(User(
        id="facts-tenant-2", email="other@example.com", first_name="Other",
        last_name="Co", password_hash="x", email_verified=True,
        business_name="Other Co", business_sells="Nothing",
    ))
    await db.commit()

    text = await run_facts_tool(db, "facts-tenant-2", "all")
    assert "Other Co" in text
    assert "Sayvors" not in text
    assert "Al-Malaz" not in text
