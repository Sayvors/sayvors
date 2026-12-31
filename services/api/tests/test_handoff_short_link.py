"""Public short review link: permanent map, live prefill, endpoint contract."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.models import HandoffLink, ReviewIssue
from app.modules.review_engine.handoff import (
    ensure_handoff_code,
    handoff_short_link,
    resolve_short_link,
)

PHONE_DIGITS = "15556259436"


async def _issue(db, channel_id, tenant, rid="r", needs_attention=True):
    issue = ReviewIssue(
        id=str(uuid.uuid4()),
        tenant_id=tenant,
        channel_id=channel_id,
        review_id=rid,
        rating=1,
        needs_attention=needs_attention,
    )
    db.add(issue)
    await db.commit()
    return issue


async def _wa_asset(db, tenant, *, phone="+1555 625 9436", active=True):
    conn = MetaConnection(
        id=f"conn-wa-{uuid.uuid4().hex[:8]}",
        tenant_id=tenant,
        provider="whatsapp",
        access_token_encrypted="x",
        status="active",
    )
    db.add(conn)
    db.add(
        MetaAsset(
            id=f"asset-wa-{uuid.uuid4().hex[:8]}",
            tenant_id=tenant,
            connection_id=conn.id,
            provider="whatsapp",
            asset_type="phone_number",
            external_asset_id=f"pn-{uuid.uuid4().hex[:8]}",
            name="Business",
            phone=phone,
            active=active,
        )
    )
    await db.commit()


async def _minted(db, channel_id, user_id, rid="r"):
    await _wa_asset(db, user_id)
    issue = await _issue(db, channel_id, user_id, rid)
    code = await ensure_handoff_code(db, tenant_id=user_id, issue=issue)
    assert code
    return issue, code


# --- the link shape -------------------------------------------------------


def test_short_link_is_normalised_and_bounded_to_web_base():
    assert (
        handoff_short_link("https://sayvors.com/", "k7m2qx")
        == "https://sayvors.com/r/K7M2QX"
    )
    # No base or no valid code -> no link, never a half URL.
    assert handoff_short_link("", "K7M2QX") == ""
    assert handoff_short_link("https://sayvors.com", "not a code!") == ""


# --- the permanent mapping ------------------------------------------------


async def test_minting_records_the_mapping(db, channel_id, user_id):
    _, code = await _minted(db, channel_id, user_id)

    row = (
        await db.execute(select(HandoffLink).where(HandoffLink.code == code))
    ).scalar_one()
    assert row.tenant_id == user_id


async def test_live_code_prefills_the_chat(db, channel_id, user_id):
    _, code = await _minted(db, channel_id, user_id)

    assert (
        await resolve_short_link(db, code)
        == f"https://wa.me/{PHONE_DIGITS}?text=%23{code}"
    )


async def test_expired_code_still_opens_the_chat(db, channel_id, user_id):
    """The customer must always reach the business, even with a dead code."""
    issue, code = await _minted(db, channel_id, user_id)
    issue.handoff_code_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await db.commit()

    assert await resolve_short_link(db, code) == f"https://wa.me/{PHONE_DIGITS}"


async def test_used_code_still_opens_the_chat(db, channel_id, user_id):
    issue, code = await _minted(db, channel_id, user_id)
    issue.handoff_code_used_at = datetime.now(timezone.utc)
    await db.commit()

    assert await resolve_short_link(db, code) == f"https://wa.me/{PHONE_DIGITS}"


async def test_rotated_code_keeps_working_through_the_mapping(db, channel_id, user_id):
    """Regression: rotation overwrites the issue's code; the printed link must
    still open the tenant's chat instead of 404-ing."""
    issue, old_code = await _minted(db, channel_id, user_id)
    issue.handoff_code = "ABCDEFGH"
    issue.handoff_code_expires_at = datetime.now(timezone.utc) + timedelta(days=1)
    await db.commit()

    assert await resolve_short_link(db, old_code) == f"https://wa.me/{PHONE_DIGITS}"


async def test_legacy_code_without_mapping_still_prefills(db, channel_id, user_id):
    issue, code = await _minted(db, channel_id, user_id)
    link = (
        await db.execute(select(HandoffLink).where(HandoffLink.code == code))
    ).scalar_one()
    await db.delete(link)
    await db.commit()

    assert (
        await resolve_short_link(db, code)
        == f"https://wa.me/{PHONE_DIGITS}?text=%23{code}"
    )


async def test_unknown_code_has_no_destination(db):
    assert await resolve_short_link(db, "K7M2QX") is None
    assert await resolve_short_link(db, "not a code!") is None


async def test_code_without_a_whatsapp_number_is_not_minted(
    db, channel_id, user_id
):
    issue = await _issue(db, channel_id, user_id)
    code = await ensure_handoff_code(db, tenant_id=user_id, issue=issue)
    assert code is None
    await db.refresh(issue)
    assert issue.handoff_code is None


# --- the public endpoint --------------------------------------------------


async def test_public_endpoint_returns_the_destination(client, db, channel_id, user_id):
    _, code = await _minted(db, channel_id, user_id)

    resp = client.get(f"/api/v1/public/handoff/{code}")

    assert resp.status_code == 200
    assert resp.json()["url"] == f"https://wa.me/{PHONE_DIGITS}?text=%23{code}"
    assert resp.headers["cache-control"] == "no-store"


async def test_public_endpoint_404_for_unknown_code(client):
    resp = client.get("/api/v1/public/handoff/K7M2QX")

    assert resp.status_code == 404
