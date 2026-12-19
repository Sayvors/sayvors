"""Instagram Autopilot: the gate, exactly-once execution and the settings API."""
from datetime import datetime, timezone

import pytest

from app.modules.channels.meta import ig_automation
from app.modules.channels.meta.ig_automation import CommentDecision, gate
from app.modules.channels.models import (
    Channel,
    ChannelComment,
    InstagramAutomationSettings,
)

NOW = datetime.now(timezone.utc)


# ── the pure gate ─────────────────────────────────────────────────────────


def test_spam_is_hidden_and_never_answered():
    raw = {"intent": "spam", "sentiment": "neutral", "should_reply": True,
           "reply": "Buy now!", "should_hide": True, "confidence": 0.99}
    d = gate(raw)
    assert d.action == "hide" and d.reply_text is None


def test_criticism_is_never_hidden_but_may_be_answered():
    raw = {"intent": "complaint", "sentiment": "negative", "should_reply": True,
           "reply": "Sorry about that - we are looking into it.",
           "should_hide": True, "confidence": 0.9}
    d = gate(raw)
    assert d.action == "reply"  # the hide was vetoed for negative feedback
    assert d.reply_text


def test_a_negative_comment_with_no_reply_is_left_visible():
    raw = {"intent": "complaint", "sentiment": "negative", "should_reply": False,
           "should_hide": True, "confidence": 0.9}
    assert gate(raw).action == "none"


def test_low_confidence_escalates():
    raw = {"intent": "question", "sentiment": "neutral", "should_reply": True,
           "reply": "Yes!", "should_hide": False, "confidence": 0.3}
    assert gate(raw, min_confidence=0.75).action == "escalate"


def test_switches_only_remove_actions():
    raw = {"intent": "praise", "sentiment": "positive", "should_reply": True,
           "reply": "Thank you!", "should_hide": False, "confidence": 0.95}
    assert gate(raw).action == "reply"
    assert gate(raw, auto_reply=False).action == "none"


# ── execute exactly once ─────────────────────────────────────────────────


async def _seed(db):
    channel = Channel(
        id="ig-auto-ch", user_id="t1", platform="instagram",
        platform_user_id="178", listing_key="178", status="active",
        access_token="enc",
    )
    comment = ChannelComment(
        id="ig-comment-1", channel_id=channel.id, platform_comment_id="c1",
        media_id="m1", direction="inbound", content="Love the coffee!",
        author_id="222", author_name="other", status="received",
        platform_timestamp=NOW,
    )
    db.add(channel)
    db.add(comment)
    db.add(InstagramAutomationSettings(channel_id=channel.id, enabled=True))
    await db.commit()
    return channel, comment


@pytest.mark.asyncio
async def test_automate_replies_once_and_stores_the_outbound_row(db, monkeypatch):
    channel, comment = await _seed(db)

    async def fake_decide(db_, ch, c, settings, *, platform="Instagram", media_context=None, thread_context=None):
        return CommentDecision("reply", "Thank you!", 0.9, "praise")

    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", fake_decide)
    monkeypatch.setattr(
        "app.modules.channels.meta.ig_automation.decrypt_token", lambda v: "tok"
    )
    sent: list[str] = []

    class _Adapter:
        async def reply_to_comment(self, comment_id, token, message):
            sent.append(message)
            return "reply-1"

        async def set_comment_hidden(self, comment_id, token, hidden=True):
            raise AssertionError("no hide on a praise reply")

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda p: _Adapter()
    )

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)
    await ig_automation.automate(db, channel, comment)  # replay: no second reply

    assert sent == ["Thank you!"]
    await db.refresh(comment)
    assert comment.action_status == "done"
    assert comment.decision == "reply"
    outbound = (
        await db.execute(
            ChannelComment.__table__.select().where(
                ChannelComment.parent_platform_comment_id == "c1"
            )
        )
    ).all()
    assert len(outbound) == 1


@pytest.mark.asyncio
async def test_the_real_decision_runs_with_a_fake_model(db, monkeypatch):
    """The real decide() path, not a stubbed one: a bad import inside it used
    to fail every live comment ('No module named ...channels.retrieval')."""
    import json
    from types import SimpleNamespace

    from app.modules.channels.models import Channel, ChannelComment
    from app.modules.channels.meta import ig_automation
    from app.modules.llm import gateway

    channel = Channel(
        id="ig-real-ch", user_id="t1", platform="instagram",
        platform_user_id="178", listing_key="178", status="active",
        access_token="enc",
    )
    comment = ChannelComment(
        id="real-c1", channel_id=channel.id, platform_comment_id="c1",
        direction="inbound", content="Do you deliver?",
        author_name="other", status="received",
    )
    db.add_all([channel, comment])
    await db.commit()

    async def _model(db_):
        return "fake:model"

    async def _complete(**kwargs):
        return SimpleNamespace(content=json.dumps({
            "intent": "question", "sentiment": "neutral",
            "should_reply": True, "reply": "Yes, we deliver!",
            "should_hide": False, "confidence": 0.9, "reason": "question",
        }))

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    decision = await ig_automation.decide(db, channel, comment, None)

    assert decision.action == "reply"
    assert decision.reply_text == "Yes, we deliver!"


async def test_a_page_token_answers_when_the_channel_has_none(db, monkeypatch):
    """Meta channel rows hold no token; the Page asset's token is used.

    Regression: the comment automation raised 'account has no access token
    stored' for every Instagram comment even with Autopilot on.
    """
    from app.modules.channels.meta import ig_automation
    from app.modules.channels.meta.ig_automation import CommentDecision
    from app.modules.channels.meta.models import MetaAsset, MetaConnection
    from app.modules.channels.models import Channel, ChannelComment

    channel = Channel(
        id="ig-token-ch", user_id="t1", platform="instagram",
        platform_user_id="178", listing_key="178", status="active",
        access_token=None,
    )
    comment = ChannelComment(
        id="tok-c1", channel_id=channel.id, platform_comment_id="c1",
        direction="inbound", content="link please", author_name="other",
        status="received",
    )
    conn = MetaConnection(
        id="mc-1", tenant_id="t1", provider="facebook",
        access_token_encrypted="x", status="active", connection_type="oauth",
    )
    page = MetaAsset(
        id="page-1", tenant_id="t1", connection_id=conn.id, provider="facebook",
        asset_type="page", external_asset_id="page-9", active=True,
        asset_metadata={"page_access_token": "page-token"},
    )
    ig = MetaAsset(
        id="ig-1", tenant_id="t1", connection_id=conn.id, provider="instagram",
        asset_type="ig_account", external_asset_id="178", active=True,
        parent_asset_id="page-1",
    )
    db.add_all([channel, comment, conn, page, ig])
    db.add(InstagramAutomationSettings(channel_id=channel.id, enabled=True))
    await db.commit()

    async def _decide(db_, ch, c, settings, *, platform="Instagram", media_context=None, thread_context=None):
        return CommentDecision("reply", "Here you go", 0.9, "question")

    monkeypatch.setattr(ig_automation, "decide", _decide)
    calls: list = []

    class _Adapter:
        async def reply_to_comment(self, comment_id, token, message):
            calls.append((comment_id, token, message))
            return "reply-1"

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda p: _Adapter()
    )

    await ig_automation.automate(db, channel, comment)

    assert calls == [("c1", "page-token", "Here you go")]
    await db.refresh(comment)
    assert comment.action_status == "done"


async def test_the_decision_sees_the_post_and_thread(db, monkeypatch):
    """Context, not just text: the model reads the post caption and the
    parent comment before deciding what this comment means."""
    import json
    from types import SimpleNamespace

    from app.modules.channels.meta import ig_automation
    from app.modules.channels.models import Channel, ChannelComment
    from app.modules.llm import gateway

    channel = Channel(
        id="ig-ctx-ch", user_id="t1", platform="instagram",
        platform_user_id="178", listing_key="178", status="active",
    )
    comment = ChannelComment(
        id="ctx-c1", channel_id=channel.id, platform_comment_id="c1",
        direction="inbound", content="is this still available?",
        author_name="other", status="received",
    )
    db.add_all([channel, comment])
    await db.commit()

    captured: dict = {}

    async def _model(db_):
        return "fake:model"

    async def _complete(**kwargs):
        captured["prompt"] = kwargs["messages"][0].content
        return SimpleNamespace(content=json.dumps({
            "intent": "question", "sentiment": "neutral",
            "should_reply": True, "reply": "Yes!",
            "should_hide": False, "confidence": 0.9, "reason": "question",
        }))

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    await ig_automation.decide(
        db, channel, comment, None,
        media_context={"caption": "Spicy burger launch", "media_type": "IMAGE"},
        thread_context="Do you have the spicy one?",
    )

    assert "Spicy burger launch" in captured["prompt"]
    assert "(image)" in captured["prompt"]
    assert "Do you have the spicy one?" in captured["prompt"]


def test_reply_language_matches_comment_script():
    from app.core.language import detect_language, reply_language_matches

    en = detect_language("🔥🙌. What's the name again!")
    ar = detect_language("هل عندكم توصيل؟")
    assert en.script == "latin" and ar.script == "arabic"
    assert reply_language_matches(en, "The name is Sayvors.")
    assert not reply_language_matches(en, "الاسم سيفورس (Sayvors).")
    assert reply_language_matches(ar, "نعم، عندنا توصيل.")
    assert not reply_language_matches(ar, "Yes, we deliver.")


@pytest.mark.asyncio
async def test_decide_retries_when_reply_language_mismatches_comment(db, monkeypatch):
    """English comment on an Arabic post must get an English reply."""
    import json
    from types import SimpleNamespace

    from app.modules.channels.meta import ig_automation
    from app.modules.llm import gateway

    channel = Channel(
        id="ig-lang-ch", user_id="t1", platform="instagram",
        platform_user_id="178", listing_key="178", status="active",
    )
    comment = ChannelComment(
        id="lang-c1", channel_id=channel.id, platform_comment_id="c1",
        media_id="m1", direction="inbound",
        content="🔥🙌. What's the name again!",
        author_name="syedsyab", status="received",
    )
    db.add_all([channel, comment])
    await db.commit()

    async def _model(db_):
        return "fake:model"

    prompts: list[str] = []
    responses = [
        json.dumps({
            "intent": "question", "sentiment": "neutral",
            "should_reply": True,
            "reply": "الاسم سيفورس (Sayvors). نبني وكلاء ذكاء اصطناعي.",
            "should_hide": False, "confidence": 0.9, "reason": "question",
        }),
        json.dumps({
            "intent": "question", "sentiment": "neutral",
            "should_reply": True,
            "reply": "The name is Sayvors.",
            "should_hide": False, "confidence": 0.9, "reason": "question",
        }),
    ]

    async def _complete(**kwargs):
        prompts.append(kwargs["messages"][0].content)
        return SimpleNamespace(content=responses[len(prompts) - 1])

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    decision = await ig_automation.decide(
        db, channel, comment, None,
        media_context={
            "caption": "في سيفورس نفتخر بثقة عملائنا.",
            "media_type": "IMAGE",
        },
    )

    assert decision.action == "reply"
    assert decision.reply_text == "The name is Sayvors."
    assert len(prompts) == 2
    assert "Comment language: English (en)" in prompts[0]
    assert "wrong language" in prompts[1]


@pytest.mark.asyncio
async def test_decide_escalates_instead_of_posting_wrong_language_reply(
    db, monkeypatch
):
    import json
    from types import SimpleNamespace

    from app.modules.channels.meta import ig_automation
    from app.modules.llm import gateway

    channel = Channel(
        id="ig-lang-ch2", user_id="t1", platform="instagram",
        platform_user_id="178", listing_key="178", status="active",
    )
    comment = ChannelComment(
        id="lang-c2", channel_id=channel.id, platform_comment_id="c2",
        media_id="m1", direction="inbound",
        content="What's the name again!", author_name="syedsyab",
        status="received",
    )
    db.add_all([channel, comment])
    await db.commit()

    async def _model(db_):
        return "fake:model"

    async def _complete(**kwargs):
        return SimpleNamespace(content=json.dumps({
            "intent": "question", "sentiment": "neutral",
            "should_reply": True,
            "reply": "الاسم سيفورس (Sayvors).",
            "should_hide": False, "confidence": 0.9, "reason": "question",
        }))

    monkeypatch.setattr(gateway, "resolve_tenant_model", _model)
    monkeypatch.setattr(gateway, "complete", _complete)

    decision = await ig_automation.decide(db, channel, comment, None)

    assert decision.action == "escalate"
    assert decision.reply_text is None
    assert "language mismatch" in decision.reason


def test_the_context_block_is_bounded_and_optional():
    from app.modules.channels.meta.ig_automation import _post_and_thread_block

    assert _post_and_thread_block(None, None) == ""
    block = _post_and_thread_block(
        {"caption": "x" * 2000, "media_type": "VIDEO"}, "y" * 2000
    )
    # Long inputs are clipped: context must not crowd out the comment.
    assert len(block) < 1200
    assert "(video)" in block


async def test_dry_run_never_calls_meta(db, monkeypatch):
    channel, comment = await _seed(db)
    settings = (
        await db.execute(
            InstagramAutomationSettings.__table__.select().where(
                InstagramAutomationSettings.channel_id == channel.id
            )
        )
    ).first()
    row = await db.get(InstagramAutomationSettings, settings[0])
    row.dry_run = True
    await db.commit()

    async def fake_decide(db_, ch, c, s, *, platform="Instagram", media_context=None, thread_context=None):
        return CommentDecision("hide", None, 0.9, "spam")

    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", fake_decide)

    def _never(provider):
        raise AssertionError("no Meta call in dry run")

    monkeypatch.setattr("app.modules.channels.meta.service.get_adapter", _never)

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)

    await db.refresh(comment)
    assert comment.action_status == "dry_run"


async def test_automate_passes_the_post_context_to_the_decision(db, monkeypatch):
    """The post-context read must actually run inside automate(), not just
    inside decide(). Regression: `token` was referenced before assignment,
    the UnboundLocalError was swallowed by the best-effort except, and every
    live comment was triaged with media_context=None."""
    channel, comment = await _seed(db)
    captured: dict = {}

    async def fake_decide(
        db_, ch, c, settings, *, platform="Instagram",
        media_context=None, thread_context=None,
    ):
        captured["media_context"] = media_context
        return CommentDecision("reply", "Thanks!", 0.9, "praise")

    class _Adapter:
        async def get_media_context(self, media_id, token):
            captured["ctx_args"] = (media_id, token)
            return {"caption": "Spicy burger launch", "media_type": "IMAGE"}

        async def reply_to_comment(self, comment_id, token, message):
            return "reply-ctx-1"

    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", fake_decide)
    monkeypatch.setattr(
        "app.modules.channels.meta.ig_automation.decrypt_token", lambda v: "tok"
    )
    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda p: _Adapter()
    )

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)

    assert captured["ctx_args"] == ("m1", "tok")
    assert captured["media_context"] == {
        "caption": "Spicy burger launch", "media_type": "IMAGE",
    }


async def test_automated_ticket_body_is_plaintext_not_double_encrypted(db, monkeypatch):
    """Comment content is encrypted at rest; open_ticket encrypts its body
    itself. Passing the stored ciphertext through encrypted it twice, so the
    ticket showed a Fernet token instead of the customer's words."""
    from sqlalchemy import select

    from app.modules.channels.meta import ig_automation
    from app.modules.channels.models import ChannelComment
    from app.modules.channels.service import (
        decrypt_message_content,
        encrypt_message_content,
    )
    from app.modules.tickets.models import Ticket

    channel, comment = await _seed(db)
    comment.content = encrypt_message_content("the soup was cold")
    await db.commit()

    async def fake_decide(
        db_, ch, c, settings, *, platform="Instagram",
        media_context=None, thread_context=None,
    ):
        return CommentDecision(
            "escalate", None, 0.2, "needs a human",
            intent="complaint", sentiment="negative",
        )

    monkeypatch.setattr(ig_automation, "decide", fake_decide)
    # The claim query updates the row; reload the object the handler holds.
    fresh = (
        await db.execute(select(ChannelComment).where(ChannelComment.id == comment.id))
    ).scalar_one()
    await ig_automation.automate(db, channel, fresh)

    ticket = (
        await db.execute(
            select(Ticket).where(
                Ticket.tenant_id == channel.user_id,
                Ticket.source == "comment",
                Ticket.source_ref == "c1",
            )
        )
    ).scalar_one_or_none()
    assert ticket is not None
    assert decrypt_message_content(ticket.body) == "the soup was cold"


# ── the deterministic pre-filter (A1) ────────────────────────────────────


def test_the_prefilter_only_settles_certain_cases():
    from app.modules.channels.meta.ig_automation import prefilter

    # Nothing to answer: pure emoji, a bare thank-you, the account itself.
    assert prefilter("❤️❤️🔥")[0] == "none"
    assert prefilter("Thanks!")[0] == "none"
    assert prefilter("شكراً")[0] == "none"
    assert prefilter("thanks", author_is_self=True)[0] == "none"
    # A thank-you WITH a question is not settled.
    assert prefilter("Thanks! Can I get the link?") is None
    # Questions and requests always reach the model.
    assert prefilter("where is my order?") is None
    assert prefilter("بكم البرجر") is None
    assert prefilter("هل عندكم توصيل") is None
    # Ordinary statements are left to the model too.
    assert prefilter("the burger was cold") is None


async def test_a_prefiltered_comment_never_calls_the_model_or_meta(db, monkeypatch):
    channel, comment = await _seed(db)
    comment.content = "Thanks!"
    await db.commit()

    async def _never(*args, **kwargs):
        raise AssertionError("the model must not run for a settled comment")

    def _never_adapter(provider):
        raise AssertionError("no Meta call for a settled comment")

    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", _never)
    monkeypatch.setattr("app.modules.channels.meta.service.get_adapter", _never_adapter)

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)

    await db.refresh(comment)
    assert comment.action_status == "skipped"
    assert comment.decision == "none"
    assert "prefilter" in (comment.decision_reason or "")


async def test_with_the_prefilter_off_the_model_runs(db, monkeypatch):
    channel, comment = await _seed(db)
    comment.content = "Thanks!"
    settings = (
        await db.execute(
            InstagramAutomationSettings.__table__.select().where(
                InstagramAutomationSettings.channel_id == channel.id
            )
        )
    ).first()
    row = await db.get(InstagramAutomationSettings, settings[0])
    row.use_prefilter = False
    await db.commit()

    calls: list = []

    async def _decide(db_, ch, c, s, **kwargs):
        calls.append(kwargs)
        return CommentDecision("none", None, 0.9, "praise")

    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", _decide)

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)

    assert len(calls) == 1


# ── A2: the cheapest-model tie-breaker ───────────────────────────────────


async def test_the_cheapest_enabled_model_is_the_fast_one(db):
    from app.modules.billing import pricing
    from app.modules.llm.gateway import resolve_fast_model
    from app.modules.llm.models import ModelConfig

    db.add_all([
        ModelConfig(model_id="groq:cheap", enabled=True),
        ModelConfig(model_id="openai:pricey", enabled=True),
        ModelConfig(model_id="groq:disabled", enabled=False),
    ])
    await db.commit()

    chosen = await resolve_fast_model(db)

    groq = pricing.rate(pricing.LLM_INPUT, "groq") + pricing.rate(pricing.LLM_OUTPUT, "groq")
    openai = pricing.rate(pricing.LLM_INPUT, "openai") + pricing.rate(pricing.LLM_OUTPUT, "openai")
    assert chosen == ("groq:cheap" if groq <= openai else "openai:pricey")


async def test_a_no_from_the_fast_model_settles_without_the_full_decision(db, monkeypatch):
    from types import SimpleNamespace

    from app.modules.llm import gateway

    channel, comment = await _seed(db)
    comment.content = "good coffee"
    await db.commit()

    async def _fast(db_):
        return "groq:fast"

    async def _complete(**kwargs):
        # Five tokens, one question: the cheap stage must stay tiny.
        assert kwargs["max_tokens"] <= 10
        return SimpleNamespace(content="NO")

    monkeypatch.setattr(gateway, "resolve_fast_model", _fast)
    monkeypatch.setattr(gateway, "complete", _complete)

    async def _never(*args, **kwargs):
        raise AssertionError("the full decision must not run after a NO")

    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", _never)

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)

    await db.refresh(comment)
    assert comment.action_status == "skipped"
    assert "fast-model" in (comment.decision_reason or "")


async def test_a_yes_from_the_fast_model_still_runs_the_full_decision(db, monkeypatch):
    from types import SimpleNamespace

    from app.modules.llm import gateway

    channel, comment = await _seed(db)
    comment.content = "good coffee"
    await db.commit()
    calls: list = []

    async def _fast(db_):
        return "groq:fast"

    async def _complete(**kwargs):
        return SimpleNamespace(content="YES")

    async def _decide(db_, ch, c, s, **kwargs):
        calls.append(kwargs)
        return CommentDecision("none", None, 0.9, "praise")

    monkeypatch.setattr(gateway, "resolve_fast_model", _fast)
    monkeypatch.setattr(gateway, "complete", _complete)
    monkeypatch.setattr("app.modules.channels.meta.ig_automation.decide", _decide)

    from app.modules.channels.meta import ig_automation

    await ig_automation.automate(db, channel, comment)

    assert len(calls) == 1


@pytest.mark.asyncio
async def test_hourly_action_cap_blocks_a_burst(db, monkeypatch):
    channel, first = await _seed(db)
    settings = await ig_automation.get_settings(db, channel.id)
    settings.hourly_action_cap = 1
    second = ChannelComment(
        id="ig-comment-2", channel_id=channel.id, platform_comment_id="c2",
        media_id="m1", direction="inbound", content="Another question?",
        author_id="333", author_name="other2", status="received",
        platform_timestamp=NOW,
    )
    db.add(second)
    await db.commit()

    async def fake_decide(
        db_, ch, c, s, *, platform="Instagram",
        media_context=None, thread_context=None,
    ):
        return CommentDecision("reply", "Thank you!", 0.9, "praise")

    monkeypatch.setattr(ig_automation, "decide", fake_decide)
    monkeypatch.setattr(ig_automation, "decrypt_token", lambda v: "tok")
    sent: list[str] = []

    class _Adapter:
        async def reply_to_comment(self, comment_id, token, message):
            sent.append(comment_id)
            return f"reply-{comment_id}"

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda p: _Adapter()
    )

    await ig_automation.automate(db, channel, first)
    await ig_automation.automate(db, channel, second)

    assert sent == ["c1"]
    await db.refresh(first)
    await db.refresh(second)
    assert first.action_status == "done"
    assert first.action_started_at is not None
    assert second.action_status == "skipped"
    assert second.action_error == "hourly automation cap reached"
    assert second.action_started_at is None


@pytest.mark.asyncio
async def test_daily_action_cap_blocks_after_quota(db, monkeypatch):
    channel, first = await _seed(db)
    settings = await ig_automation.get_settings(db, channel.id)
    settings.daily_action_cap = 1
    settings.hourly_action_cap = 10
    second = ChannelComment(
        id="ig-comment-3", channel_id=channel.id, platform_comment_id="c3",
        media_id="m1", direction="inbound", content="Are you open?",
        author_id="444", author_name="other3", status="received",
        platform_timestamp=NOW,
    )
    db.add(second)
    await db.commit()

    async def fake_decide(
        db_, ch, c, s, *, platform="Instagram",
        media_context=None, thread_context=None,
    ):
        return CommentDecision("reply", "Yes!", 0.9, "question")

    monkeypatch.setattr(ig_automation, "decide", fake_decide)
    monkeypatch.setattr(ig_automation, "decrypt_token", lambda v: "tok")

    class _Adapter:
        async def reply_to_comment(self, comment_id, token, message):
            raise AssertionError("daily cap must stop the Meta call")

    monkeypatch.setattr(
        "app.modules.channels.meta.service.get_adapter", lambda p: _Adapter()
    )

    # A fresh in-flight action already reserves the single daily slot.
    first.action_status = "running"
    first.action_started_at = NOW
    await db.commit()

    await ig_automation.automate(db, channel, second)

    await db.refresh(second)
    assert second.action_status == "skipped"
    assert second.action_error == "daily automation cap reached"


# ── settings API ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_automation_settings_roundtrip_and_tenant_scope(
    client, db, user_id, other_user_id,
):
    db.add(Channel(
        id="ig-own", user_id=user_id, platform="instagram",
        platform_user_id="178", listing_key="ig-own", status="active",
    ))
    db.add(Channel(
        id="ig-other", user_id=other_user_id, platform="instagram",
        platform_user_id="179", listing_key="ig-other", status="active",
    ))
    await db.commit()

    got = client.get("/api/v1/meta/instagram/178/automation")
    assert got.status_code == 200, got.text
    assert got.json()["enabled"] is False
    assert got.json()["daily_action_cap"] == 20
    assert got.json()["hourly_action_cap"] == 5

    put = client.put(
        "/api/v1/meta/instagram/178/automation",
        json={
            "enabled": True, "auto_hide": False,
            "min_confidence": 0.9, "hourly_action_cap": 3,
        },
    )
    assert put.status_code == 200, put.text
    assert put.json()["enabled"] is True
    assert put.json()["auto_hide"] is False
    assert put.json()["hourly_action_cap"] == 3

    foreign = client.put(
        "/api/v1/meta/instagram/179/automation", json={"enabled": True}
    )
    assert foreign.status_code == 404

    bad = client.put(
        "/api/v1/meta/instagram/178/automation", json={"min_confidence": 2}
    )
    assert bad.status_code == 422
