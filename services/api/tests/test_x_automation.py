"""X Autopilot: the decision gate, exactly-once execution and the settings API."""
from datetime import datetime, timedelta, timezone

import pytest

from app.modules.channels.models import Channel, XAutomationSettings, XMention
from app.modules.channels.x import mention_actions, mention_policy
from app.modules.channels.x.mention_policy import MentionDecision, gate

NOW = datetime.now(timezone.utc)


# ── the pure gate: the model proposes, the rules veto ─────────────────────


@pytest.mark.asyncio
async def test_the_real_mention_policy_decide_runs(db, monkeypatch):
    """The real decide() path, not a stubbed one: a bad import inside it used
    to fail every live mention ('No module named ...channels.retrieval')."""
    import json
    from types import SimpleNamespace

    from app.modules.llm import gateway

    channel = Channel(
        id="x-real-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    mention = XMention(
        channel_id=channel.id, post_id="p1", author_id="222",
        text="thanks, great service!", kind="mention", created_at=NOW,
    )
    db.add_all([channel, mention])
    await db.commit()

    async def _model(db_):
        return "fake:model"

    async def _complete(**kwargs):
        return SimpleNamespace(content=json.dumps({
            "intent": "praise", "sentiment": "positive",
            "should_reply": True, "reply": "Thank you!",
            "should_like": True, "should_bookmark": False,
            "confidence": 0.9, "reason": "praise",
        }))

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    decision = await mention_policy.decide(db, channel, mention)

    assert decision.action == "like_reply"
    assert decision.reply_text == "Thank you!"


def test_spam_and_abuse_never_get_a_public_reaction():
    raw = {"intent": "spam", "sentiment": "neutral", "should_reply": True,
           "reply": "Hi!", "should_like": True, "confidence": 0.99}
    d = gate(raw)
    assert d.action == "none" and d.reply_text is None


def test_a_negative_mention_is_never_liked_but_may_be_answered():
    raw = {"intent": "complaint", "sentiment": "negative", "should_reply": True,
           "reply": "Sorry about the wait - we are looking into it.",
           "should_like": True, "confidence": 0.9}
    d = gate(raw)
    assert d.action == "reply"  # the like was vetoed


def test_low_confidence_escalates_instead_of_acting():
    raw = {"intent": "question", "sentiment": "neutral", "should_reply": True,
           "reply": "Yes!", "should_like": True, "confidence": 0.4}
    d = gate(raw, min_confidence=0.75)
    assert d.action == "escalate" and d.reply_text is None


def test_switches_can_only_remove_actions():
    raw = {"intent": "praise", "sentiment": "positive", "should_reply": True,
           "reply": "Thank you!", "should_like": True, "confidence": 0.95}
    assert gate(raw).action == "like_reply"
    assert gate(raw, auto_like=False).action == "reply"
    assert gate(raw, auto_reply=False).action == "like"
    assert gate(raw, auto_like=False, auto_reply=False).action == "none"


def test_one_character_reply_is_not_a_reply():
    raw = {"intent": "praise", "sentiment": "positive", "should_reply": True,
           "reply": "   ", "should_like": False, "confidence": 0.9}
    assert gate(raw).action == "none"


def test_bookmark_is_only_used_when_nothing_public_is_proposed():
    raw = {"intent": "neutral", "sentiment": "neutral", "should_reply": False,
           "should_like": False, "should_bookmark": True, "confidence": 0.8}
    assert gate(raw).action == "bookmark"


# ── execute exactly once ──────────────────────────────────────────────────


async def _mention(db, *, days_old=0) -> tuple[XMention, Channel]:
    channel = Channel(
        id="x-auto-ch", user_id="t1", platform="x", platform_user_id="111",
        listing_key="111", status="active",
    )
    mention = XMention(
        channel_id=channel.id, post_id="p1", author_id="222",
        author_username="other", text="thank you for the great service!",
        kind="mention", created_at=NOW - timedelta(days=days_old),
    )
    db.add(channel)
    db.add(mention)
    db.add(XAutomationSettings(channel_id=channel.id, enabled=True))
    await db.commit()
    return mention, channel


@pytest.mark.asyncio
async def test_automate_acts_once_and_records_the_decision(db, monkeypatch):
    from app.modules.channels.x import mentions

    mention, channel = await _mention(db)

    async def fake_decide(db_, ch, m, settings):
        return MentionDecision("like_reply", "Glad to help!", 0.9, "praise")

    monkeypatch.setattr(mention_actions.mention_policy, "decide", fake_decide)

    async def fake_token(db_, ch):
        return "at"

    monkeypatch.setattr(mention_actions, "fresh_access_token", fake_token)
    posted: list[tuple] = []

    class _Client:
        def __init__(self, token):
            pass

        async def post(self, path, body):
            posted.append((path, body))
            return {"data": {"liked": True}}

    monkeypatch.setattr(mention_actions, "XClient", _Client)
    replies: list[dict] = []

    async def fake_send(db_, **kwargs):
        replies.append(kwargs)

    monkeypatch.setattr(mentions, "send_reply", fake_send)

    await mention_actions.automate(db, channel, mention)
    # A redelivery / poll overlap must not act twice.
    await mention_actions.automate(db, channel, mention)

    assert posted == [("/users/111/likes", {"tweet_id": "p1"})]
    assert replies == [{
        "tenant_id": "t1", "mention_id": mention.id, "text": "Glad to help!",
    }]
    await db.refresh(mention)
    assert mention.action_status == "done"
    assert mention.decision == "like_reply"
    assert mention.liked_at is not None


@pytest.mark.asyncio
async def test_dry_run_records_without_acting(db, monkeypatch):
    mention, channel = await _mention(db)
    settings = await mention_actions.get_settings(db, channel.id)
    settings.dry_run = True
    await db.commit()

    async def fake_decide(db_, ch, m, s):
        return MentionDecision("like", None, 0.9, "praise")

    monkeypatch.setattr(mention_actions.mention_policy, "decide", fake_decide)

    class _Never:
        def __init__(self, token):
            raise AssertionError("no X call in dry run")

    monkeypatch.setattr(mention_actions, "XClient", _Never)

    await mention_actions.automate(db, channel, mention)

    await db.refresh(mention)
    assert mention.action_status == "dry_run"
    assert mention.liked_at is None


@pytest.mark.asyncio
async def test_old_mention_is_left_to_the_human_queue(db, monkeypatch):
    mention, channel = await _mention(db, days_old=3)

    async def _never(*args, **kwargs):
        raise AssertionError("history must not be automated")

    monkeypatch.setattr(mention_actions.mention_policy, "decide", _never)

    await mention_actions.automate(db, channel, mention)

    await db.refresh(mention)
    assert mention.action_status is None


@pytest.mark.asyncio
async def test_disabled_autopilot_does_nothing(db):
    mention, channel = await _mention(db)
    settings = await mention_actions.get_settings(db, channel.id)
    settings.enabled = False
    await db.commit()

    await mention_actions.automate(db, channel, mention)

    await db.refresh(mention)
    assert mention.action_status is None


@pytest.mark.asyncio
async def test_x_mention_reply_language_is_enforced(db, monkeypatch):
    import json
    from types import SimpleNamespace

    from app.modules.llm import gateway

    mention, channel = await _mention(db)
    mention.text = "love this, what's the name again?"
    await db.commit()

    async def _model(db_):
        return "fake:model"

    prompts: list[str] = []
    responses = [
        json.dumps({
            "intent": "question", "sentiment": "positive",
            "should_reply": True, "reply": "الاسم سيفورس.",
            "should_like": False, "should_bookmark": False,
            "confidence": 0.9, "reason": "question",
        }),
        json.dumps({
            "intent": "question", "sentiment": "positive",
            "should_reply": True, "reply": "The name is Sayvors.",
            "should_like": False, "should_bookmark": False,
            "confidence": 0.9, "reason": "question",
        }),
    ]

    async def _complete(**kwargs):
        prompts.append(kwargs["messages"][0].content)
        return SimpleNamespace(content=responses[len(prompts) - 1])

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    decision = await mention_policy.decide(db, channel, mention)

    assert decision.action == "reply"
    assert decision.reply_text == "The name is Sayvors."
    assert len(prompts) == 2


@pytest.mark.asyncio
async def test_hourly_action_cap_blocks_x_burst(db, monkeypatch):
    mention, channel = await _mention(db)
    second = XMention(
        channel_id=channel.id, post_id="p2", author_id="333",
        author_username="other2", text="great service!",
        kind="mention", created_at=NOW,
    )
    db.add(second)
    settings = await mention_actions.get_settings(db, channel.id)
    settings.hourly_action_cap = 1
    await db.commit()

    async def fake_decide(db_, ch, m, s):
        return MentionDecision("like", None, 0.9, "praise")

    monkeypatch.setattr(mention_actions.mention_policy, "decide", fake_decide)

    async def fake_token(db_, ch):
        return "at"

    monkeypatch.setattr(mention_actions, "fresh_access_token", fake_token)
    posted: list[tuple] = []

    class _Client:
        def __init__(self, token):
            pass

        async def post(self, path, body):
            posted.append((path, body))
            return {"data": {"liked": True}}

    monkeypatch.setattr(mention_actions, "XClient", _Client)

    await mention_actions.automate(db, channel, mention)
    await mention_actions.automate(db, channel, second)

    assert posted == [("/users/111/likes", {"tweet_id": "p1"})]
    await db.refresh(mention)
    await db.refresh(second)
    assert mention.action_status == "done"
    assert mention.action_started_at is not None
    assert second.action_status == "skipped"
    assert second.action_error == "hourly automation cap reached"
    assert second.action_started_at is None


@pytest.mark.asyncio
async def test_daily_action_cap_blocks_x_after_quota(db, monkeypatch):
    mention, channel = await _mention(db)
    second = XMention(
        channel_id=channel.id, post_id="p3", author_id="444",
        author_username="other3", text="thanks!",
        kind="mention", created_at=NOW,
    )
    db.add(second)
    settings = await mention_actions.get_settings(db, channel.id)
    settings.daily_action_cap = 1
    settings.hourly_action_cap = 10
    await db.commit()

    async def _never(*args, **kwargs):
        raise AssertionError("daily cap must stop the X decision")

    monkeypatch.setattr(mention_actions.mention_policy, "decide", _never)

    mention.action_status = "running"
    mention.action_started_at = NOW
    await db.commit()

    await mention_actions.automate(db, channel, second)

    await db.refresh(second)
    assert second.action_status == "skipped"
    assert second.action_error == "daily automation cap reached"


# ── settings API ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_automation_settings_endpoint_roundtrip_and_tenant_scope(
    client, db, user_id, other_user_id,
):
    db.add(Channel(
        id="x-own", user_id=user_id, platform="x", platform_user_id="111",
        listing_key="x-own", status="active",
    ))
    db.add(Channel(
        id="x-other", user_id=other_user_id, platform="x", platform_user_id="999",
        listing_key="x-other", status="active",
    ))
    await db.commit()

    got = client.get("/api/v1/channels/x/automation?channel_id=x-own")
    assert got.status_code == 200, got.text
    assert got.json()["enabled"] is False  # safe default, nothing stored yet
    assert got.json()["auto_like"] is True
    assert got.json()["daily_action_cap"] == 20
    assert got.json()["hourly_action_cap"] == 5

    put = client.put(
        "/api/v1/channels/x/automation?channel_id=x-own",
        json={
            "enabled": True, "dry_run": True,
            "min_confidence": 0.9, "hourly_action_cap": 2,
        },
    )
    assert put.status_code == 200, put.text
    assert put.json()["enabled"] is True
    assert put.json()["dry_run"] is True
    assert put.json()["min_confidence"] == 0.9
    assert put.json()["hourly_action_cap"] == 2

    # Another tenant's channel is a 404, never a silent edit.
    foreign = client.put(
        "/api/v1/channels/x/automation?channel_id=x-other",
        json={"enabled": True},
    )
    assert foreign.status_code == 404

    bad = client.put(
        "/api/v1/channels/x/automation?channel_id=x-own",
        json={"min_confidence": 1.5},
    )
    assert bad.status_code == 422
