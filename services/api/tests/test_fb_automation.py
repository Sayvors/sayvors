"""Facebook comment Autopilot: shared executor, FB settings and adapter."""
from datetime import datetime, timezone

import pytest

from app.modules.channels.meta import fb_automation, ig_automation
from app.modules.channels.meta.ig_automation import CommentDecision
from app.modules.channels.models import (
    Channel,
    ChannelComment,
    FacebookAutomationSettings,
)

NOW = datetime.now(timezone.utc)


async def _seed(db):
    channel = Channel(
        id="fb-auto-ch", user_id="t1", platform="facebook",
        platform_user_id="page-1", listing_key="page-1", status="active",
        access_token="enc",
    )
    comment = ChannelComment(
        id="fb-c1", channel_id=channel.id, platform_comment_id="c1",
        media_id="m1", direction="inbound", content="Great service!",
        author_id="222", author_name="other", status="received",
        platform_timestamp=NOW,
    )
    db.add_all([
        channel,
        comment,
        FacebookAutomationSettings(channel_id=channel.id, enabled=True),
    ])
    await db.commit()
    return channel, comment


@pytest.mark.asyncio
async def test_facebook_autopilot_uses_the_shared_executor(db, monkeypatch):
    channel, comment = await _seed(db)

    async def fake_decide(db_, ch, c, settings, *, platform="Instagram", media_context=None, thread_context=None):
        assert platform == "facebook"
        assert isinstance(settings, FacebookAutomationSettings)
        return CommentDecision("reply", "Thank you!", 0.9, "praise")

    monkeypatch.setattr(ig_automation, "decide", fake_decide)
    monkeypatch.setattr(ig_automation, "decrypt_token", lambda value: "tok")
    sent: list[tuple] = []

    class _Adapter:
        async def reply_to_comment(self, comment_id, token, message):
            sent.append((comment_id, message))
            return "reply-1"

        async def set_comment_hidden(self, *args, **kwargs):
            raise AssertionError("no hide on praise")

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda platform: _Adapter()
    )

    await fb_automation.automate(db, channel, comment)
    await fb_automation.automate(db, channel, comment)  # replay: no second reply

    assert sent == [("c1", "Thank you!")]
    await db.refresh(comment)
    assert comment.action_status == "done"
    assert comment.decision == "reply"


@pytest.mark.asyncio
async def test_facebook_autopilot_reads_the_post_context(db, monkeypatch):
    """The Facebook Settings 'Read the post' switch must actually work:
    the shared executor asks FacebookAdapter for the post's message/type."""
    channel, comment = await _seed(db)
    captured: dict = {}

    async def fake_decide(
        db_, ch, c, settings, *, platform="Instagram",
        media_context=None, thread_context=None,
    ):
        captured["media_context"] = media_context
        captured["platform"] = platform
        return CommentDecision("reply", "Thank you!", 0.9, "praise")

    class _Adapter:
        async def get_media_context(self, post_id, token):
            captured["ctx_args"] = (post_id, token)
            return {"caption": "Weekend market", "media_type": "status"}

        async def reply_to_comment(self, comment_id, token, message):
            return "reply-ctx-1"

    monkeypatch.setattr(ig_automation, "decide", fake_decide)
    monkeypatch.setattr(ig_automation, "decrypt_token", lambda value: "tok")
    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda platform: _Adapter()
    )

    await fb_automation.automate(db, channel, comment)

    assert captured["platform"] == "facebook"
    assert captured["ctx_args"] == ("m1", "tok")
    assert captured["media_context"] == {
        "caption": "Weekend market", "media_type": "status",
    }


@pytest.mark.asyncio
async def test_facebook_automation_endpoint_roundtrip_and_scope(
    client, db, user_id, other_user_id,
):
    db.add(Channel(
        id="fb-own", user_id=user_id, platform="facebook",
        platform_user_id="page-own", listing_key="fb-own", status="active",
    ))
    db.add(Channel(
        id="fb-other", user_id=other_user_id, platform="facebook",
        platform_user_id="page-other", listing_key="fb-other", status="active",
    ))
    await db.commit()

    got = client.get("/api/v1/meta/facebook/page-own/automation")
    assert got.status_code == 200, got.text
    assert got.json()["enabled"] is False  # safe default until turned on
    assert got.json()["hourly_action_cap"] == 5

    put = client.put(
        "/api/v1/meta/facebook/page-own/automation",
        json={"enabled": True, "dry_run": True},
    )
    assert put.status_code == 200, put.text
    assert put.json()["enabled"] is True
    assert put.json()["dry_run"] is True

    foreign = client.put(
        "/api/v1/meta/facebook/page-other/automation", json={"enabled": True}
    )
    assert foreign.status_code == 404
