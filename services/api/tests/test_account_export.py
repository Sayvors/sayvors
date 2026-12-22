"""GDPR account export: real tenant data, readable messages, no secrets."""
import uuid

from app.modules.analytics.models import ReviewInsight
from app.modules.channels.models import Channel, ChannelMessage
from app.modules.channels.service import (
    encrypt_contact_phone,
    encrypt_message_content,
    hash_contact_phone,
)


async def test_export_returns_tenant_data_and_decrypts_messages(client, db, user_id):
    channel = Channel(
        id=str(uuid.uuid4()),
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="export-acc-1",
        display_name="Export Location",
        status="active",
    )
    db.add(channel)
    await db.flush()
    phone = "+966500001111"
    db.add(
        ChannelMessage(
            id=str(uuid.uuid4()),
            channel_id=channel.id,
            direction="inbound",
            content=encrypt_message_content("hello export"),
            content_type="text",
            status="delivered",
            contact_phone=encrypt_contact_phone(phone),
            contact_phone_hash=hash_contact_phone(phone),
            is_ai=False,
            handled_by="human",
        )
    )
    db.add(
        ReviewInsight(
            user_id=user_id,
            channel_id=channel.id,
            review_id="export-review-1",
            rating=5,
            review_text="Great",
            reviewer_name="Reviewer",
            sentiment="positive",
            enrichment_status="done",
        )
    )
    await db.commit()

    response = client.get("/api/v1/account/export")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["email"] == "test@sayvors.com"
    assert channel.id in {row["id"] for row in body["channels"]}
    # Stored encrypted, exported readable: portability means the owner can
    # actually use the data.
    assert [msg["content"] for msg in body["messages"]] == ["hello export"]
    assert len(body["review_insights"]) == 1
    assert "password_hash" not in response.text
