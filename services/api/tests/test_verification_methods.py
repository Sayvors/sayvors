"""Verification methods: support the five merchant methods, close partner-only paths."""
import pytest

from app.modules.channels import router as channels_router
from app.modules.channels.google_reviews import GoogleReviewsClient
from app.modules.channels.models import VerificationRecord

CHANNEL = "test-channel-0000-0000-0000-000000000001"


def test_options_drop_placeholder_and_partner():
    options = [
        {},
        {"verificationMethod": "TRUSTED_PARTNER", "announcement": "partner"},
        {"verificationMethod": "SMS", "phoneNumber": "+966500000000"},
        {"verificationMethod": "AUTO"},
    ]

    assert channels_router._supported_verification_options(options) == [
        {"verificationMethod": "SMS", "phoneNumber": "+966500000000"},
        {"verificationMethod": "AUTO"},
    ]


@pytest.mark.parametrize(
    ("status", "latest", "options", "state", "expected"),
    [
        ("verified", None, [], {}, None),
        ("required", None, [{"verificationMethod": "SMS"}], {}, None),
        ("under_review", None, [], {}, "under_review"),
        (
            "failed",
            {"method": "AUTO", "state": "FAILED"},
            [],
            {"hasBusinessAuthority": False},
            "instant_failed",
        ),
        (
            "failed",
            {"method": "SMS", "state": "FAILED"},
            [],
            {"hasBusinessAuthority": False},
            "attempt_failed",
        ),
        (
            "required",
            None,
            [],
            {"hasBusinessAuthority": False},
            "no_business_authority",
        ),
        ("unstarted", None, [], {}, "no_method"),
    ],
)
def test_provider_error_codes(status, latest, options, state, expected):
    code, message = channels_router._verification_provider_error(
        status, latest, options, state
    )

    assert code == expected
    assert (message is None) == (expected is None)


class _OkResponse:
    status_code = 200

    def json(self):
        return {
            "verification": {
                "name": "locations/l/verifications/v1",
                "state": "PENDING",
            }
        }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "kwargs", "expected"),
    [
        ("AUTO", {}, {"method": "AUTO", "languageCode": "ar"}),
        (
            "SMS",
            {"phone_number": "+966500000000"},
            {"method": "SMS", "languageCode": "ar", "phoneNumber": "+966500000000"},
        ),
        (
            "PHONE_CALL",
            {"phone_number": "+966500000000"},
            {
                "method": "PHONE_CALL",
                "languageCode": "ar",
                "phoneNumber": "+966500000000",
            },
        ),
        (
            "EMAIL",
            {"email_address": "owner@sayvors.com"},
            {
                "method": "EMAIL",
                "languageCode": "ar",
                "emailAddress": "owner@sayvors.com",
            },
        ),
        (
            "ADDRESS",
            {"mailer_contact": "Sayvors Owner"},
            {
                "method": "ADDRESS",
                "languageCode": "ar",
                "mailerContact": "Sayvors Owner",
            },
        ),
    ],
)
async def test_verify_location_payload_per_method(
    monkeypatch, method, kwargs, expected
):
    captured: dict = {}

    async def fake_request(self, http_method, url, **kw):
        captured["json"] = kw.get("json")
        return _OkResponse()

    monkeypatch.setattr(GoogleReviewsClient, "_authed_request", fake_request)
    client = GoogleReviewsClient("token")
    try:
        result = await client.verify_location(
            "loc-1", method=method, language_code="ar", **kwargs
        )
    finally:
        await client.close()

    assert captured["json"] == expected
    assert result["state"] == "PENDING"


async def _allow_verifications(db) -> None:
    from sqlalchemy import select

    from app.modules.billing.models import Plan

    plan = (
        await db.execute(select(Plan).where(Plan.slug == "free-trial"))
    ).scalar_one()
    features = dict(plan.features or {})
    features["verifications"] = True
    plan.features = features
    await db.commit()


@pytest.mark.asyncio
async def test_start_verification_is_rate_limited(client, db, channel_id, monkeypatch):
    await _allow_verifications(db)

    async def deny(*args, **kwargs):
        return False

    monkeypatch.setattr(channels_router, "rate_limit", deny)

    resp = client.post(
        f"/api/v1/channels/{CHANNEL}/verification",
        json={"method": "SMS", "phone_number": "+966500000000"},
    )

    assert resp.status_code == 429
    assert "Too many verification attempts" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_complete_verification_is_rate_limited(
    client, db, channel_id, monkeypatch
):
    await _allow_verifications(db)
    db.add(VerificationRecord(
        channel_id=channel_id,
        status="pending",
        provider_name="locations/l/verifications/v1",
    ))
    await db.commit()

    async def deny(*args, **kwargs):
        return False

    monkeypatch.setattr(channels_router, "rate_limit", deny)

    resp = client.post(
        f"/api/v1/channels/{CHANNEL}/verification/complete",
        json={"pin": "123456"},
    )

    assert resp.status_code == 429
    assert "Too many PIN attempts" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_trusted_partner_cannot_be_started(client, db, channel_id):
    await _allow_verifications(db)

    resp = client.post(
        f"/api/v1/channels/{CHANNEL}/verification",
        json={"method": "TRUSTED_PARTNER"},
    )

    assert resp.status_code == 422
