"""Reply generation model fallback (no network)."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.modules.channels import review_reply
from app.modules.llm.providers.base import LLMResponse, LLMUsage, ProviderError


def _resp(text):
    return LLMResponse(
        content=text, provider="groq", model="openai/gpt-oss-120b",
        usage=LLMUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30),
        finish_reason="stop",
    )


class _FakeDB:
    """The generator closes the session before the LLM call."""

    async def close(self):
        return None


class _DeadProvider:
    async def __call__(self, **kwargs):
        raise ProviderError("openai", "API key not configured", 503)


class _GroqProvider:
    def __init__(self):
        self.models_seen = []

    async def __call__(self, **kwargs):
        self.models_seen.append(kwargs["model"])
        return _resp("Thank you for the great review!")


def _shim_session_factory(session):
    """Redirect the engine's private log-write session to the test DB."""

    class _Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return False

    return _Factory()


def _analysis_json(**over):
    import json as _json

    base = {"sentiment": "positive", "emotion": "joy", "intent": ["praise"],
            "issue_type": None, "product_reference": None, "urgency": "low",
            "customer_request": None, "language": "en"}
    base.update(over)
    return _json.dumps(base)


class _AnalysisProvider:
    def __init__(self, analysis_text):
        self.analysis_text = analysis_text
        self.calls = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs["model"])
        return _resp(self.analysis_text)


class _ReplyProvider:
    def __init__(self, text):
        self.text = text
        self.captured = {}

    async def __call__(self, **kwargs):
        self.captured["prompt"] = "\n".join(
            m.content for m in kwargs["messages"])
        self.captured["system"] = kwargs.get("system_prompt")
        return _resp(self.text)


async def _enable_test_model(db, model_id="groq:oss-120b",
                             provider="groq"):
    """Admin-enabled model rows so explicit choices validate."""
    from app.modules.channels.service import encrypt_token
    from app.modules.llm.models import ModelConfig, ProviderConfig

    db.add(ProviderConfig(
        provider=provider, key_encrypted=encrypt_token("gsk_test"),
        enabled=True,
    ))
    db.add(ModelConfig(model_id=model_id, enabled=True))
    await db.commit()


@pytest.mark.asyncio
async def test_dead_model_fails_loudly_without_fallback(monkeypatch, db, user_id):
    """No model fallbacks: a dead configured model raises (single attempt)
    so the admin fixes the key instead of silently switching providers."""
    import app.modules.review_engine.service as eng
    import app.modules.review_engine.understanding as und

    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(eng, "_async_session", _shim_session_factory(db))
    await _enable_test_model(db, "openai:gpt-4o-mini", provider="openai")
    calls = []

    class _DeadCountingProvider:
        async def __call__(self, **kwargs):
            calls.append(kwargs["model"])
            raise ProviderError("openai", "API key not configured", 503)

    monkeypatch.setattr(und, "complete", _DeadCountingProvider())
    from app.modules.review_engine.schemas import ReviewEngineRequest

    req = ReviewEngineRequest(review_text="Loved it", rating=5,
                              reviewer_name="Sara",
                              model="openai:gpt-4o-mini")
    with pytest.raises(ProviderError):
        await eng.process_review(req, user_id, db)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_no_retry_when_groq_itself_fails(monkeypatch, db, user_id):
    import app.modules.review_engine.service as eng
    import app.modules.review_engine.understanding as und

    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(eng, "_async_session", _shim_session_factory(db))
    await _enable_test_model(db, "groq:oss-120b", provider="groq")
    calls = []

    class _Fail:
        async def __call__(self, **kwargs):
            calls.append(kwargs["model"])
            raise ProviderError("groq", "boom", 502)

    monkeypatch.setattr(und, "complete", _Fail())
    from app.modules.review_engine.schemas import ReviewEngineRequest

    req = ReviewEngineRequest(review_text="Loved it", rating=5,
                              reviewer_name="Sara",
                              model="groq:oss-120b")
    with pytest.raises(ProviderError):
        await eng.process_review(req, user_id, db)
    assert calls == ["groq:oss-120b"]


@pytest.mark.asyncio
async def test_rejected_status_round_trips(db, user_id, channel_id):
    """Regression: 'rejected' must be a loadable enum value (500 on discard)."""
    from app.modules.channels.models import ReviewReply

    db.add(ReviewReply(
        id="rr-rej-1", channel_id=channel_id, review_id="accounts/a/locations/l/reviews/x",
        rating=4, review_text="t", reviewer_name="n",
        reply_text="draft", status="rejected",
    ))
    await db.commit()
    db.expunge_all()
    row = await db.get(ReviewReply, "rr-rej-1")
    assert row is not None
    assert row.status == "rejected"


# ── reply language: Arabic review → Arabic reply (engine level) ──

@pytest.mark.asyncio
async def test_arabic_review_gets_arabic_language_instruction(monkeypatch, db, user_id):
    import app.modules.review_engine.generator as gen
    import app.modules.review_engine.service as eng
    import app.modules.review_engine.understanding as und

    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(eng, "_async_session", _shim_session_factory(db))
    await _enable_test_model(db, "groq:oss-120b", provider="groq")
    monkeypatch.setattr(
        und, "complete", _AnalysisProvider(_analysis_json(language="ar"))
    )
    reply = _ReplyProvider("شكراً جزيلاً على تقييمك!")
    monkeypatch.setattr(gen, "complete", reply)

    from app.modules.review_engine.schemas import ReviewEngineRequest

    req = ReviewEngineRequest(
        review_text="الطعام رائع والخدمة ممتازة", rating=5,
        reviewer_name="أحمد", model="groq:oss-120b")
    resp = await eng.process_review(req, user_id, db)
    assert resp.response_text == "شكراً جزيلاً على تقييمك!"
    assert "in Arabic" in reply.captured["prompt"]
    assert "Write your ENTIRE reply in Arabic" in reply.captured["prompt"]


@pytest.mark.asyncio
async def test_english_review_gets_language_match_rule(monkeypatch, db, user_id):
    import app.modules.review_engine.generator as gen
    import app.modules.review_engine.service as eng
    import app.modules.review_engine.understanding as und

    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(eng, "_async_session", _shim_session_factory(db))
    await _enable_test_model(db, "groq:oss-120b", provider="groq")
    monkeypatch.setattr(
        und, "complete", _AnalysisProvider(_analysis_json())
    )
    reply = _ReplyProvider("Thanks for the kind words!")
    monkeypatch.setattr(gen, "complete", reply)

    from app.modules.review_engine.schemas import ReviewEngineRequest

    req = ReviewEngineRequest(review_text="Loved it", rating=5,
                              reviewer_name="Sara",
                              model="groq:oss-120b")
    resp = await eng.process_review(req, user_id, db)
    assert resp.response_text == "Thanks for the kind words!"
    # English review: the engine must not steer toward any other language.
    assert "العربية" not in reply.captured["prompt"]
    assert "in Arabic" not in reply.captured["prompt"]


@pytest.mark.asyncio
async def test_process_review_does_not_close_the_callers_session(
    monkeypatch, db, user_id, channel_id
):
    """The engine must never close a session it does not own.

    `process_review` used to call `db.close()` before generation to free the
    pooled connection. On a caller-owned session that detaches every ORM object
    and silently drops pending writes: the reviews worker generated an edit
    follow-up draft, "committed" on the closed session, and the draft never
    reached the database — while the same close also released the review's
    admission lock mid-pipeline.
    """
    import app.modules.review_engine.generator as gen
    import app.modules.review_engine.service as eng
    import app.modules.review_engine.understanding as und

    from app.modules.channels.models import ReviewReply
    from app.modules.review_engine.schemas import ReviewEngineRequest
    from sqlalchemy import select

    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(eng, "_async_session", _shim_session_factory(db))
    await _enable_test_model(db, "groq:oss-120b", provider="groq")
    monkeypatch.setattr(und, "complete", _AnalysisProvider(_analysis_json()))
    monkeypatch.setattr(gen, "complete", _ReplyProvider("Thanks for the kind words!"))

    db.add(ReviewReply(
        id="rr-pending-1", channel_id=channel_id,
        review_id="accounts/a/locations/l/reviews/pending",
        rating=4, review_text="old text", reviewer_name="n",
        reply_text="published text", status="posted",
    ))
    await db.flush()  # the caller's queued, uncommitted write

    req = ReviewEngineRequest(
        review_text="Loved it", rating=5, reviewer_name="Sara",
        model="groq:oss-120b",
    )
    await eng.process_review(req, user_id, db)

    # The row is still attached: read it back through a fresh statement rather
    # than the identity map, then edit and commit. With the old close() the
    # flush above was rolled back and the row did not exist at all.
    stored = (
        await db.execute(
            select(ReviewReply).where(ReviewReply.id == "rr-pending-1")
        )
    ).scalar_one()
    stored.reply_text = "written after generation"
    await db.commit()

    text = (
        await db.execute(
            select(ReviewReply.reply_text).where(ReviewReply.id == "rr-pending-1")
        )
    ).scalar_one()
    assert text == "written after generation"


@pytest.mark.asyncio
async def test_mock_mode_arabic_review_returns_arabic_reply(monkeypatch):
    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", True)
    config = SimpleNamespace(model="groq:oss-120b", tone="friendly")
    channel = SimpleNamespace(id=None, user_id=None)
    text, _ = await review_reply.generate_auto_reply(
        config, channel, 5, "مطعم رائع جداً", "أحمد", None
    )
    # Arabic script present, no English canned text
    assert any("؀" <= ch <= "ۿ" for ch in text)
    assert "Thank you" not in text


# ── question-type reviews: inquiries, not feedback (engine requirements) ──

def _question_analysis():
    from app.modules.review_engine.schemas import ReviewAnalysis

    return ReviewAnalysis(sentiment="neutral", emotion="curiosity",
                          intent=["question"], issue_type=None,
                          product_reference=None, urgency="low",
                          customer_request="هل تبيعون شاورما؟", language="ar")


def test_question_review_requirements_never_thank():
    """"هل تبيعون شاورما؟" is an inquiry — requirements must not instruct
    the model to thank the reviewer for a "wonderful review"."""
    from app.modules.review_engine.service import build_requirements

    reqs = build_requirements(_question_analysis(), [], [], [], None,
                              "Business identity: test restaurant")
    blob = "\n".join(reqs)
    assert "QUESTION" in blob
    assert "Do NOT thank" in blob
    assert "thank the reviewer warmly" not in blob


def test_question_without_context_bans_invention():
    """No verified facts — the requirements forbid inventing a menu."""
    from app.modules.review_engine.service import build_requirements

    reqs = build_requirements(_question_analysis(), [], [], [], None, None)
    blob = "\n".join(reqs)
    assert "do NOT invent products" in blob
    assert "follow up with accurate details" in blob


@pytest.mark.asyncio
async def test_mock_mode_question_gets_answer_not_thanks(monkeypatch):
    monkeypatch.setattr("app.config.settings.GOOGLE_REVIEWS_MOCK", True)
    config = SimpleNamespace(model="groq:oss-120b", tone="friendly")
    channel = SimpleNamespace(id=None, user_id=None)
    ar, _ = await review_reply.generate_auto_reply(
        config, channel, 5, "هل تبيعون شاورما؟", "سعيد", None
    )
    assert "سؤالك" in ar
    en, _ = await review_reply.generate_auto_reply(
        config, channel, 5, "Do you sell shawarma?", "Saeed", None
    )
    assert "question" in en.lower()


# ── outbox retry endpoint ─────────────────────────────────

@pytest.mark.asyncio
async def test_retry_failed_reply_returns_to_queue(db, user_id, channel_id, client):
    """Retry: a failed publish row goes back to pending_approval, error cleared."""
    from app.modules.channels.models import ReviewReply

    db.add(ReviewReply(
        id="rr-retry-1", channel_id=channel_id, review_id="accounts/a/locations/l/reviews/xyz",
        rating=5, review_text="Great", reviewer_name="Ali",
        reply_text="Thanks, Ali!", status="failed", error="No refresh token available",
    ))
    await db.commit()

    r = client.post(
        f"/api/v1/channels/{channel_id}/reviews/rr-retry-1/retry",
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending_approval"
    assert body["error"] is None


@pytest.mark.asyncio
async def test_retry_failed_reply_regenerates_empty_text(db, user_id, channel_id, client):
    """Retry with empty text (generation failure) regenerates the draft."""
    from app.modules.channels.models import ReviewReply

    db.add(ReviewReply(
        id="rr-retry-2", channel_id=channel_id, review_id="accounts/a/locations/l/reviews/xyz2",
        rating=4, review_text="Nice place", reviewer_name="Omar",
        reply_text="", status="failed", error="LLM down",
    ))
    await db.commit()

    r = client.post(
        f"/api/v1/channels/{channel_id}/reviews/rr-retry-2/retry",
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending_approval"
    assert len(body["reply_text"]) > 5
    assert body["error"] is None


@pytest.mark.asyncio
async def test_retry_rejects_non_failed(db, user_id, channel_id, client):
    """Retry only applies to failed rows."""
    from app.modules.channels.models import ReviewReply

    db.add(ReviewReply(
        id="rr-retry-3", channel_id=channel_id, review_id="accounts/a/locations/l/reviews/xyz3",
        rating=5, review_text="Great", reviewer_name="Ali",
        reply_text="Thanks!", status="posted",
    ))
    await db.commit()

    r = client.post(
        f"/api/v1/channels/{channel_id}/reviews/rr-retry-3/retry",
        headers={"host": "localhost"},
    )
    assert r.status_code == 400


# ── edit any response ───────────────────────────────────────

def _reply(row_id, channel_id, status, **over):
    from app.modules.channels.models import ReviewReply

    base = dict(
        id=row_id, channel_id=channel_id, review_id="accounts/a/locations/l/reviews/edit-1",
        rating=5, review_text="Great", reviewer_name="Ali",
        reply_text="Thanks!", status=status,
    )
    base.update(over)
    return ReviewReply(**base)


@pytest.mark.asyncio
async def test_edit_posted_sends_back_for_approval(db, user_id, channel_id, client):
    """Editing a posted reply updates the text and re-queues it — the
    update only goes live after a fresh approval."""
    db.add(_reply("rr-edit-1", channel_id, "posted", generation_attempt=1))
    await db.commit()

    r = client.put(
        f"/api/v1/channels/{channel_id}/reviews/rr-edit-1",
        json={"reply_text": "Thanks, updated!"},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["reply_text"] == "Thanks, updated!"
    assert body["status"] == "pending_approval"
    assert body["generation_attempt"] == 2


@pytest.mark.asyncio
async def test_edit_failed_requeues(db, user_id, channel_id, client):
    db.add(_reply("rr-edit-2", channel_id, "failed", error="boom"))
    await db.commit()

    r = client.put(
        f"/api/v1/channels/{channel_id}/reviews/rr-edit-2",
        json={"reply_text": "Retry text"},
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending_approval"
    assert body["error"] is None


@pytest.mark.asyncio
async def test_edit_rejected_still_refused(db, user_id, channel_id, client):
    db.add(_reply("rr-edit-3", channel_id, "rejected"))
    await db.commit()

    r = client.put(
        f"/api/v1/channels/{channel_id}/reviews/rr-edit-3",
        json={"reply_text": "Nope"},
        headers={"host": "localhost"},
    )
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_reject_marks_draft_dismissed(db, user_id, channel_id, client):
    """Rejecting a draft marks the insight so auto-pipelines stop drafting."""
    from app.modules.analytics.models import ReviewInsight

    db.add(ReviewInsight(
        channel_id=channel_id, review_id="accounts/a/locations/l/reviews/edit-1", user_id=user_id,
        rating=5, review_text="Great", reviewer_name="Ali",
    ))
    db.add(_reply("rr-reject-1", channel_id, "pending_approval"))
    await db.commit()

    r = client.delete(
        f"/api/v1/channels/{channel_id}/reviews/rr-reject-1",
        headers={"host": "localhost"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"

    from sqlalchemy import select as _select

    db.expunge_all()  # endpoint committed via its own session
    insight = (await db.execute(
        _select(ReviewInsight).where(
            ReviewInsight.channel_id == channel_id,
            ReviewInsight.review_id == "accounts/a/locations/l/reviews/edit-1",
        )
    )).scalar_one()
    assert insight.draft_dismissed is True


@pytest.mark.asyncio
async def test_insights_carry_latest_response(db, user_id, channel_id, client):
    """The review list carries each review's response for inline editing."""
    from datetime import datetime, timezone

    from app.modules.analytics.models import ReviewInsight

    db.add(ReviewInsight(
        id="ins-resp-1", user_id=user_id, channel_id=channel_id,
        review_id="accounts/a/locations/l/reviews/edit-1", rating=5, review_text="Great",
        reviewer_name="Ali", sentiment="positive", sentiment_score=0.9,
        topics=[], products=[], problems=[], enrichment_status="done",
        replied=True, review_updated_at=datetime.now(timezone.utc),
    ))
    db.add(_reply("rr-edit-4", channel_id, "posted", reply_text="Live text"))
    await db.commit()

    r = client.get("/api/v1/analytics/reviews/insights", headers={"host": "localhost"})
    assert r.status_code == 200
    item = [i for i in r.json()["items"] if i["id"] == "ins-resp-1"][0]
    assert item["reply_id"] == "rr-edit-4"
    assert item["reply_text"] == "Live text"
    assert item["reply_status"] == "posted"


@pytest.mark.asyncio
async def test_approve_clears_edited_flag(db, user_id, channel_id, client, monkeypatch):
    """Posting the follow-up answers the edit: the 'edited' card must go."""
    from datetime import datetime, timezone

    from sqlalchemy import select as _select

    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels import google_reviews
    from app.modules.channels import service as channels_service
    from app.modules.channels import router as channels_router

    monkeypatch.setattr(channels_router.settings, "GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(channels_service, "decrypt_token", lambda v: "tok")

    class _FakeClient:
        def __init__(self, access_token, refresh_token=None):
            pass

        async def reply_to_review(self, review_id, text):
            self.review_id = review_id

        async def read_reply_state(self, review_id, attempts=2):
            return {"state": "approved", "policy_violation": None}

        async def close(self):
            return None

    monkeypatch.setattr(google_reviews, "GoogleReviewsClient", _FakeClient)
    from app.modules.channels.models import Channel

    channel = await db.get(Channel, channel_id)
    channel.access_token = "enc-access"
    channel.refresh_token = "enc-refresh"
    native_id = "accounts/a/locations/l/reviews/r9"
    db.add(ReviewInsight(
        channel_id=channel_id, review_id=native_id, user_id=user_id,
        rating=5, review_text="New text", reviewer_name="Ali",
        edited=True, edited_at=datetime.now(timezone.utc),
        previous_review_text="Old text",
    ))
    db.add(_reply("rr-approve-9", channel_id, "pending_approval",
                  **{"review_id": native_id, "review_text": "New text"}))
    await db.commit()

    r = client.post(
        f"/api/v1/channels/{channel_id}/reviews/rr-approve-9/approve",
        headers={"host": "localhost"},
    )
    assert r.status_code == 200, r.text[:200]
    assert r.json()["status"] == "posted"

    db.expunge_all()  # endpoint committed via its own session
    insight = (await db.execute(
        _select(ReviewInsight).where(
            ReviewInsight.channel_id == channel_id,
            ReviewInsight.review_id == native_id,
        )
    )).scalar_one()
    assert insight.edited is False
    assert insight.edited_at is None


@pytest.mark.asyncio
async def test_approve_404_keeps_the_draft_retryable(
    db, user_id, channel_id, client, monkeypatch
):
    """A Google 404 is ambiguous (deleted, or not yet in the API).

    Discarding the draft made the reply vanish and left the cached review
    claiming it had been replied. The draft must survive as `failed` so the
    merchant can publish again once Google exposes the review.
    """
    from datetime import datetime, timezone

    from sqlalchemy import select as _select

    from app.modules.analytics.models import ReviewInsight
    from app.modules.channels import google_reviews
    from app.modules.channels import router as channels_router
    from app.modules.channels import service as channels_service
    from app.modules.channels.models import Channel, ReviewReply

    monkeypatch.setattr(channels_router.settings, "GOOGLE_REVIEWS_MOCK", False)
    monkeypatch.setattr(channels_service, "decrypt_token", lambda v: "tok")

    class _PendingAtIndexClient:
        def __init__(self, access_token, refresh_token=None):
            pass

        async def reply_to_review(self, review_id, text):
            raise google_reviews.GoogleReviewsError("not found", 404)

        async def close(self):
            return None

    monkeypatch.setattr(
        google_reviews, "GoogleReviewsClient", _PendingAtIndexClient
    )
    channel = await db.get(Channel, channel_id)
    channel.access_token = "enc-access"
    channel.refresh_token = "enc-refresh"
    native_id = "accounts/a/locations/l/reviews/r-lagging"
    db.add(ReviewInsight(
        channel_id=channel_id, review_id=native_id, user_id=user_id,
        rating=5, review_text="New review", reviewer_name="Ali",
        replied=True, replied_at=datetime.now(timezone.utc),
        enrichment_status="done",
    ))
    db.add(_reply("rr-approve-lagging", channel_id, "pending_approval", **{
        "review_id": native_id, "review_text": "New review",
    }))
    await db.commit()

    r = client.post(
        f"/api/v1/channels/{channel_id}/reviews/rr-approve-lagging/approve",
        headers={"host": "localhost"},
    )
    assert r.status_code == 409, r.text[:200]

    db.expunge_all()  # endpoint committed via its own session
    reply = (await db.execute(
        _select(ReviewReply).where(ReviewReply.id == "rr-approve-lagging")
    )).scalar_one()
    assert reply.status == "failed"
    assert reply.reply_text == "Thanks!"
    assert "try publishing again" in reply.error.lower()
    insight = (await db.execute(
        _select(ReviewInsight).where(
            ReviewInsight.channel_id == channel_id,
            ReviewInsight.review_id == native_id,
        )
    )).scalar_one()
    assert insight.removed_at is None




