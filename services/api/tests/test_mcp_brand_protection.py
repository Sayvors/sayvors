"""MCP tools for Guard Brand Protection: reads, report guide and writes."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.asyncio
NOW = datetime.now(timezone.utc)


@contextmanager
def _mcp_context(
    tenant: str,
    *,
    scopes: set[str] | None = None,
    channel_scope: set[str] | None = None,
):
    from app.modules.mcp_server import auth

    scopes = scopes or {
        "sayvors:read",
        "sayvors:draft",
        "sayvors:write",
        "sayvors:publish",
    }
    tokens = [
        auth._current_tenant.set(tenant),
        auth._current_scopes.set(frozenset(scopes)),
        auth._current_channel_scope.set(
            frozenset(channel_scope) if channel_scope is not None else None
        ),
        auth._current_credential.set(
            auth.McpCredential(
                kind="pat", credential_id="tok-brand-test"
            )
        ),
    ]
    try:
        yield
    finally:
        auth._current_credential.reset(tokens[3])
        auth._current_channel_scope.reset(tokens[2])
        auth._current_scopes.reset(tokens[1])
        auth._current_tenant.reset(tokens[0])


def _factory(db, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    factory = async_sessionmaker(
        db.bind, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr("app.database.async_session", factory)
    return factory


def _allow_rate_limit(monkeypatch):
    async def _allow(*args, **kwargs):
        return True

    monkeypatch.setattr("app.modules.mcp_server.tooling.rate_limit", _allow)


async def _seed(db, user_id: str):
    from app.modules.guard import brand_protection as bp
    from app.modules.guard.models import GuardBrandScan
    from app.modules.users.models import User

    user = await db.get(User, user_id)
    if user is None:
        db.add(
            User(
                id=user_id,
                email="brand-mcp@example.com",
                first_name="Brand",
                last_name="Owner",
                password_hash="x",
                business_name="Sayvors",
            )
        )
    else:
        user.email = "brand-mcp@example.com"
        user.first_name = "Brand"
        user.last_name = "Owner"
        user.business_name = "Sayvors"
    await db.commit()
    brand = await bp.ensure_brand(db, user_id)
    brand.name = "Sayvors"
    brand.normalized_name = "sayvors"
    brand.official_domains = ["sayvors.com"]
    brand.official_domains_manual = True
    brand.region_codes = []
    brand.region_codes_manual = True
    brand.alert_email = "alerts@sayvors.com"
    brand.scan_enabled = True
    await db.commit()
    await bp._upsert_whitelist_row(
        db,
        brand,
        {
            "place_id": "ChIJ-sayvors-official",
            "official_name": "Sayvors Riyadh",
            "official_phone": "+966500000001",
            "official_website": "https://sayvors.com",
            "address": "Riyadh, SA",
        },
        now=NOW,
    )
    scan_id = "scan-mcp-1"
    fake, _ = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_FAKE,
        place_id="ChIJ-sayvors-fake",
        listing_name="Sayvors Riyadh clone",
        address="Olaya, Riyadh",
        detected_value={
            "name": "Sayvors Riyadh clone",
            "phone": "+966555555555",
            "website": "https://sayvors-scam.example",
            "address": "Olaya, Riyadh",
            "reasons": ["brand_name_match", "website_not_official"],
        },
        expected_value={
            "official_names": ["Sayvors Riyadh"],
            "official_phones": ["+966500000001"],
            "official_websites": ["sayvors.com"],
        },
        severity="high",
        confidence=0.95,
        scan_id=scan_id,
        now=NOW,
    )
    tamper, _ = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_TAMPER,
        place_id="ChIJ-sayvors-official",
        listing_name="Sayvors Riyadh",
        address="Riyadh, SA",
        detected_value={
            "changes": [
                {
                    "field": "phone_primary",
                    "label": "Phone",
                    "old": "+966500000001",
                    "new": "+966555555555",
                },
                {
                    "field": "website",
                    "label": "Website",
                    "old": "https://sayvors.com",
                    "new": "https://sayvors.com",
                    "origin": "pending_edit",
                },
            ],
            "phone": "+966555555555",
        },
        expected_value={"phone": "+966500000001"},
        severity="high",
        confidence=1.0,
        scan_id=scan_id,
        now=NOW,
    )
    website, _ = await bp._upsert_alert(
        db,
        brand,
        alert_type=bp.ALERT_TYPE_IMPERSONATION,
        place_id="web:sayvors-login.xyz",
        listing_name="Sayvors Secure Login",
        address="sayvors-login.xyz",
        detected_value={
            "domain": "sayvors-login.xyz",
            "url": "https://sayvors-login.xyz/account",
            "description": "Sign in to your Sayvors account",
            "signals": ["brand_in_domain", "login_form"],
        },
        expected_value={"official_domains": ["sayvors.com"]},
        severity="high",
        confidence=0.94,
        scan_id=scan_id,
        now=NOW,
    )
    db.add(
        GuardBrandScan(
            id=scan_id,
            tenant_id=user_id,
            brand_id=brand.id,
            source="mcp",
            status="ok",
            queries=5,
            candidates=27,
            website_queries=3,
            website_candidates=6,
            alerts_created=3,
            alerts=[],
            error=None,
            created_at=NOW,
        )
    )
    await db.commit()
    return brand, fake, tamper, website


async def test_mcp_brand_read_tools_status_alerts_scans_and_report_guide(
    db, user_id, monkeypatch
):
    _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    brand, fake, tamper, website = await _seed(db, user_id)
    from app.modules.mcp_server.tools.brand_protection import (
        sayvors_guard_alert_report_guide,
        sayvors_guard_brand_alerts,
        sayvors_guard_brand_scan,
        sayvors_guard_brand_scans,
        sayvors_guard_brand_status,
    )

    with _mcp_context(user_id):
        status = await sayvors_guard_brand_status()
        assert "Sayvors Guard Brand protection - Sayvors" in status
        assert "Countries: Worldwide" in status
        assert "Official domains: sayvors.com" in status
        assert "Official branches: 1" in status
        assert "Alerts: 3 open of 3 total" in status
        assert "website risks: 1" in status
        assert "website protection: on" in status
        assert "Latest scan result: ok" in status

        alerts = await sayvors_guard_brand_alerts(limit=10)
        assert fake.id in alerts and tamper.id in alerts and website.id in alerts
        assert "FAKE_LISTING" in alerts
        assert "WEBSITE_IMPERSONATION" in alerts
        assert "sayvors-login.xyz" in alerts
        assert "detected by" in alerts
        assert "| scheduled |" in alerts
        assert "Website (pending edit)" in alerts

        websites = await sayvors_guard_brand_alerts(
            alert_type="WEBSITE_IMPERSONATION"
        )
        assert website.id in websites
        assert fake.id not in websites
        invalid = await sayvors_guard_brand_alerts(alert_type="NOPE")
        assert "Unknown alert_type" in invalid
        bad_status = await sayvors_guard_brand_alerts(status="NOPE")
        assert "Unknown status" in bad_status

        scans = await sayvors_guard_brand_scans()
        assert "scan-mcp-1" in scans
        assert "| mcp |" in scans
        detail = await sayvors_guard_brand_scan("scan-mcp-1")
        assert fake.id in detail
        assert "New alerts: 3" in detail
        assert "Changes:" in detail
        assert "Detected by: scheduled" in detail
        assert (
            "Where it came from: official branch listing differs from the saved branch"
            in detail
        )
        assert "Attribution note:" in detail
        assert "Website: pending edit (value not published yet)" in detail
        assert "Signals: brand_in_domain, login_form" in detail
        assert "not found" in await sayvors_guard_brand_scan("missing-scan")

        guide = await sayvors_guard_alert_report_guide(fake.id)
        assert "Google report guide" in guide
        assert "Select this in Google's form: Website" in guide
        assert "https://www.google.com/maps/place/?q=place_id:ChIJ-sayvors-fake" in guide
        assert "sayvors-scam.example" in guide
        assert "Before you submit" in guide
        assert "Full name" in guide and "Brand Owner" in guide
        website_guide = await sayvors_guard_alert_report_guide(website.id)
        assert "Safe Browsing" in website_guide
        assert "not found" in await sayvors_guard_alert_report_guide("missing")


async def test_mcp_brand_write_tools_scan_status_and_whitelist(
    db, user_id, monkeypatch
):
    factory = _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    brand, fake, tamper, website = await _seed(db, user_id)
    from app.modules.guard import brand_protection as bp
    from app.modules.guard.models import GuardAlert, GuardBrand
    from app.modules.mcp_server.tools.brand_protection import (
        sayvors_run_guard_brand_scan,
        sayvors_update_guard_alert_status,
        sayvors_whitelist_guard_alert,
    )

    rate_calls: list[tuple] = []

    async def _scan_rate_limit(key, limit, window, **kwargs):
        rate_calls.append((key, limit, window, kwargs))
        return _allow_result[0]

    _allow_result = [True]
    monkeypatch.setattr(
        "app.modules.auth.rate_limit.rate_limit", _scan_rate_limit
    )
    captured: list[tuple[str, str]] = []

    async def fake_scan_brand(db_, brand_, *, source="scheduled"):
        captured.append((brand_.id, source))
        return {
            "configured": True,
            "brand_id": brand_.id,
            "scan_id": "scan-mcp-new",
            "queries": 4,
            "candidates": 12,
            "website_queries": 2,
            "website_candidates": 3,
            "alerts_created": 1,
            "alerts": [
                {
                    "id": "alert-new-1",
                    "type": "FAKE_LISTING",
                    "place_id": "ChIJ-new",
                    "name": "Sayvors new clone",
                }
            ],
            "website_error": None,
        }

    monkeypatch.setattr(bp, "scan_brand", fake_scan_brand)

    with _mcp_context(user_id):
        updated = await sayvors_update_guard_alert_status(
            fake.id, "REPORTED", notes="Submitted complaint"
        )
        assert fake.id in updated and "REPORTED" in updated
        assert "status must be" in await sayvors_update_guard_alert_status(
            fake.id, "OPEN"
        )
        assert "not found" in await sayvors_update_guard_alert_status(
            "missing-alert", "REPORTED"
        )

        whitelisted = await sayvors_whitelist_guard_alert(website.id)
        assert website.id in whitelisted and "IGNORED" in whitelisted
        assert "official/approved" in whitelisted
        rejected = await sayvors_whitelist_guard_alert(tamper.id)
        assert "Only fake-listing or website alerts" in rejected
        assert "not found" in await sayvors_whitelist_guard_alert("missing")

        scan = await sayvors_run_guard_brand_scan()
        assert "scan-mcp-new" in scan
        assert "New alerts: 1" in scan
        assert "Sayvors new clone" in scan
        assert "Scan detail:" in scan
        assert captured == [(brand.id, "mcp")]
        assert rate_calls[-1] == (
            f"guard:brand-scan:{user_id}",
            10,
            3600,
            {"fail_closed": True},
        )
        _allow_result[0] = False
        denied = await sayvors_run_guard_brand_scan()
        assert "limit reached" in denied

    async with factory() as check_db:
        fake_row = (
            await check_db.execute(
                select(GuardAlert).where(GuardAlert.id == fake.id)
            )
        ).scalar_one()
        assert fake_row.status == "REPORTED"
        assert fake_row.notes == "Submitted complaint"
        website_row = (
            await check_db.execute(
                select(GuardAlert).where(GuardAlert.id == website.id)
            )
        ).scalar_one()
        assert website_row.status == "IGNORED"
        brand_row = await check_db.get(GuardBrand, brand.id)
        assert brand_row is not None
        assert "sayvors-login.xyz" in brand_row.approved_domains


async def test_mcp_brand_profile_settings_and_keywords(db, user_id, monkeypatch):
    _factory(db, monkeypatch)
    _allow_rate_limit(monkeypatch)
    await _seed(db, user_id)
    from app.modules.mcp_server.tools.brand_protection import (
        sayvors_add_guard_brand_keyword,
        sayvors_guard_brand_profile,
        sayvors_remove_guard_brand_keyword,
        sayvors_update_guard_brand_profile,
    )

    with _mcp_context(user_id):
        profile = await sayvors_guard_brand_profile()
        assert "Brand Protection profile - Sayvors" in profile
        assert "Official domains: sayvors.com" in profile
        assert "Search countries: Worldwide" in profile
        assert "Website protection: ON" in profile

        updated = await sayvors_update_guard_brand_profile(
            name="Sayvors HR",
            alert_email="owner@sayvors.com",
            official_domains=["sayvors.com", "www.sayvors.com"],
            approved_domains=["partner.sayvors.com"],
            region_codes=["SA", "AE"],
            scan_enabled=True,
            website_scan_enabled=False,
            scan_interval_hours=6,
        )
        assert "Brand Protection profile updated - Sayvors HR" in updated
        assert "Search countries: SA, AE" in updated
        assert "Website protection: OFF" in updated
        assert "partner.sayvors.com" in updated

        keyword = await sayvors_add_guard_brand_keyword("سيفورز", "ar")
        assert "Added Brand Protection keyword" in keyword
        profile_after = await sayvors_guard_brand_profile()
        assert "سيفورز" in profile_after
        # keyword line includes id in parentheses
        keyword_id = profile_after.split("سيفورز (", 1)[1].split(")", 1)[0]

        removed = await sayvors_remove_guard_brand_keyword(keyword_id)
        assert "Removed Brand Protection keyword" in removed
        missing = await sayvors_remove_guard_brand_keyword(keyword_id)
        assert "not found" in missing

        cleared = await sayvors_update_guard_brand_profile(region_codes=["WORLDWIDE"])
        assert "Search countries: Worldwide" in cleared

        invalid = await sayvors_update_guard_brand_profile(region_codes=["SAX"])
        assert "2-letter country code" in invalid


async def test_mcp_brand_tools_are_denied_for_location_scoped_credentials(
    db, user_id, monkeypatch
):
    from mcp.server.mcpserver.exceptions import ToolError

    _allow_rate_limit(monkeypatch)
    from app.modules.mcp_server.tools.brand_protection import (
        sayvors_guard_brand_alerts,
        sayvors_guard_brand_profile,
        sayvors_guard_brand_status,
        sayvors_update_guard_brand_profile,
    )

    with _mcp_context(user_id, channel_scope={"ch-a"}):
        with pytest.raises(ToolError, match="Location-restricted MCP connection"):
            await sayvors_guard_brand_status()
        with pytest.raises(ToolError, match="Location-restricted MCP connection"):
            await sayvors_guard_brand_profile()
        with pytest.raises(ToolError, match="Location-restricted MCP connection"):
            await sayvors_guard_brand_alerts()
        with pytest.raises(ToolError, match="Location-restricted MCP connection"):
            await sayvors_update_guard_brand_profile(name="Nope")
