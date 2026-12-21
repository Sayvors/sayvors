"""Conversation stats, voice notes, and the durable lead follow-up engine.

Covers the pieces that must fail safe: a classifier outage never blocks a
reply, a voice problem never costs the customer their reply, and lead
follow-ups fire through the durable scheduler exactly as scheduled —
cancelled by the customer's reply, bounded, and dispatched with zero LLM
calls.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.channels.meta import consumer as meta_consumer
from app.modules.channels.meta import thread_stats as ts
from app.modules.channels.meta import thread_state as tstate
from app.modules.channels.meta import voice as vo
from app.modules.tts import registry as tts_registry
from app.modules.tts.engines import fish as fish_engine
from app.modules.channels.meta.models import MetaAsset, MetaConnection
from app.modules.channels.models import (
    Channel,
    ChannelMessage,
    Lead,
    LeadAction,
    WhatsAppThreadState,
)
from app.modules.channels.service import (
    decrypt_contact_phone,
    decrypt_message_content,
    encrypt_contact_phone,
    hash_contact_phone,
)
from conftest import TEST_ENGINE

_PHONE_ID = "pn-voice-test-1"
_WAMID = "wamid.voice.test.1"
_FROM = "15550002"


# ── thread_stats: parsing + fallbacks ──

def test_parse_classification_accepts_clean_json():
    parsed = ts.parse_classification('{"language": "ur", "confused": true, "awaiting_user": false, "urgent": true}')
    assert parsed == {
        "language": "ur", "confused": True,
        "awaiting_user": False, "urgent": True,
    }


def test_parse_classification_accepts_wrapped_and_regional():
    parsed = ts.parse_classification('Sure! {"language": "ur-PK", "confused": false, "awaiting_user": true} thanks')
    assert parsed == {
        "language": "ur", "confused": False,
        "awaiting_user": True, "urgent": False,
    }


def test_parse_classification_rejects_garbage_and_unknown_language():
    assert ts.parse_classification(None) is None
    assert ts.parse_classification("") is None
    assert ts.parse_classification("no json here") is None
    assert ts.parse_classification('{"language": "klingon", "confused": true}') is None


def test_script_language_fallback():
    assert ts._script_language("مرحبا كيف حالك") == "ar"
    assert ts._script_language("नमस्ते आप कैसे हैं") == "hi"
    assert ts._script_language("আপনি কেমন আছেন") == "bn"
    assert ts._script_language("hello there") == "en"
    assert ts._script_language("") == "en"


@pytest.mark.asyncio
async def test_classify_thread_uses_llm_result(db, channel_id, monkeypatch):
    # At least one transcript line — the classifier is skipped otherwise.
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="inbound",
        content="سلام، میں پشمینو شرما چاہتا ہوں", status="delivered",
        contact_phone=_FROM,
        contact_phone_hash=hash_contact_phone(_FROM),
    ))
    await db.commit()

    class _Resp:
        content = '{"language": "ps", "confused": true, "awaiting_user": true}'

    class _Provider:
        async def complete(self, req):
            assert req.purpose == "whatsapp.thread_stats"
            return _Resp()

    async def _model(db_):
        return "groq:llama-3.1-8b-instant"

    import app.modules.llm.service as llm_service

    monkeypatch.setattr(llm_service, "resolve_tenant_model", _model)
    monkeypatch.setattr(
        "app.modules.llm.providers.registry.get_provider_for_model",
        lambda model_id: _Provider(),
    )
    stats = await ts.classify_thread(db, channel_id, _FROM)
    assert stats == {
        "language": "ps", "confused": True,
        "awaiting_user": True, "urgent": False,
    }


@pytest.mark.asyncio
async def test_classify_thread_falls_back_to_script_heuristic(db, channel_id, monkeypatch):
    """No enabled model (or a raise) must degrade — never block the reply."""
    async def _no_model(db_):
        raise ValueError("No AI model is enabled by your administrator.")

    import app.modules.llm.service as llm_service

    monkeypatch.setattr(llm_service, "resolve_tenant_model", _no_model)
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="inbound",
        content="یہ کیا ہے؟ مجھے سمجھ نہیں آیا", status="delivered",
        contact_phone=_FROM,
        contact_phone_hash=hash_contact_phone(_FROM),
    ))
    await db.commit()

    stats = await ts.classify_thread(db, channel_id, _FROM)
    assert stats["language"] == "ar"  # Arabic script -> safe default
    assert stats["confused"] is False
    assert stats["awaiting_user"] is False


@pytest.mark.asyncio
async def test_classify_ignores_history_before_last_voice_note(db, channel_id, monkeypatch):
    """Voice hysteresis: confusion expressed BEFORE the last voice note is
    old news — the note answered it. Only post-voice messages count, so a
    customer's 'okay' after a voice note cannot re-trigger voice."""
    from app.modules.tts.models import VoiceModelConfig

    now = datetime.now(timezone.utc)
    # Confusion, then the AI's voice note (the remedy), then a calm "okay".
    # The old confusion is Arabic-script on purpose: if the filter failed,
    # the fallback heuristic would read it and answer "ar" instead of "en".
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="inbound",
        content="میں الجھن میں ہوں، یہ کیا ہے؟", status="delivered",
        contact_phone=_FROM,
        created_at=now - timedelta(minutes=5),
    ))
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="outbound",
        content="No problem, let me explain out loud.", content_type="audio",
        status="sent", contact_phone=_FROM,
        contact_phone_hash=hash_contact_phone(_FROM),
        created_at=now - timedelta(minutes=3),
    ))
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="inbound",
        content="okay thanks", status="delivered", contact_phone=_FROM,
        created_at=now - timedelta(minutes=1),
    ))
    await db.commit()

    # With no LLM available the classifier falls through to the heuristic —
    # which must see ONLY "okay thanks" (post-voice), never the old confusion.
    async def _no_model(db_):
        raise ValueError("No AI model is enabled by your administrator.")

    import app.modules.llm.service as llm_service

    monkeypatch.setattr(llm_service, "resolve_tenant_model", _no_model)

    stats = await ts.classify_thread(db, channel_id, _FROM)
    assert stats["language"] == "en"  # "okay thanks" is English, not Arabic
    assert stats["confused"] is False

    # And a different contact is unaffected by this thread's voice note.
    stats_other = await ts.classify_thread(db, channel_id, "19998887777")
    assert stats_other["language"] == "en"  # no rows -> heuristic on ""


@pytest.mark.asyncio
async def test_classify_counts_messages_after_voice_note(db, channel_id, monkeypatch):
    """Fresh confusion AFTER a voice note must still be visible to the
    classifier (the filter only hides pre-voice history)."""
    now = datetime.now(timezone.utc)
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="outbound",
        content="Here you go.", content_type="audio",
        status="sent", contact_phone=_FROM,
        contact_phone_hash=hash_contact_phone(_FROM),
        created_at=now - timedelta(minutes=3),
    ))
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel_id, direction="inbound",
        content="wait what?? i still dont understand", status="delivered",
        contact_phone=_FROM,
        contact_phone_hash=hash_contact_phone(_FROM),
        created_at=now - timedelta(minutes=1),
    ))
    await db.commit()

    class _Resp:
        content = '{"language": "en", "confused": true, "awaiting_user": false}'

    class _Provider:
        async def complete(self, req):
            # The transcript must contain the fresh confusion but NOT the
            # pre-voice era — there is none here, but the fresh message
            # alone proves the filter did not eat post-voice history.
            assert "still dont understand" in req.messages[0].content
            return _Resp()

    async def _model(db_):
        return "groq:llama-3.1-8b-instant"

    import app.modules.llm.service as llm_service

    monkeypatch.setattr(llm_service, "resolve_tenant_model", _model)
    monkeypatch.setattr(
        "app.modules.llm.providers.registry.get_provider_for_model",
        lambda model_id: _Provider(),
    )
    stats = await ts.classify_thread(db, channel_id, _FROM)
    assert stats["confused"] is True


# ── voice: tier normalization, engine resolution, synthesis guards ──

def test_normalize_voice_tier():
    assert vo.normalize_voice_tier(None) == "off"
    assert vo.normalize_voice_tier("") == "off"
    assert vo.normalize_voice_tier("ON") == "off"
    assert vo.normalize_voice_tier("simple") == "simple"
    assert vo.normalize_voice_tier("advanced") == "advanced"


def test_engine_supports_language():
    assert tts_registry.engine_supports_language("*", "ur") is True
    assert tts_registry.engine_supports_language("ar,ur", "ur") is True
    assert tts_registry.engine_supports_language("ar,ur", "en") is False
    assert tts_registry.engine_supports_language("", "en") is True  # empty reads as *
    assert tts_registry.engine_supports_language("EN", "en") is True


async def _engine(db, **fields):
    from app.modules.tts.models import VoiceModelConfig

    defaults = {
        "id": str(uuid.uuid4()),
        "label": fields.pop("label", "engine"),
        "provider": "edge",
        "tier": "simple",
        "languages": "*",
        "enabled": True,
    }
    defaults.update(fields)
    row = VoiceModelConfig(**defaults)
    db.add(row)
    await db.commit()
    return row


@pytest.mark.asyncio
async def test_resolve_prefers_keyed_engine_over_edge(db):
    await _engine(db, label="edge simple", provider="edge", tier="simple")
    await _engine(db, label="fish simple", provider="fish", tier="simple",
                  key_encrypted="x")
    engine = await tts_registry.resolve_engine(db, "simple", "en")
    assert engine.label == "fish simple"


@pytest.mark.asyncio
async def test_resolve_filters_by_tier_and_language_and_enabled(db):
    await _engine(db, label="edge advanced", provider="edge", tier="advanced")
    await _engine(db, label="off row", provider="fish", tier="simple",
                  enabled=False)
    await _engine(db, label="ur only", provider="fish", tier="simple",
                  languages="ur", key_encrypted="x")

    assert await tts_registry.resolve_engine(db, "simple", "en") is None  # only disabled rows
    engine = await tts_registry.resolve_engine(db, "advanced", "bn")
    assert engine.label == "edge advanced"
    engine = await tts_registry.resolve_engine(db, "simple", "ur")
    assert engine.label == "ur only"


@pytest.mark.asyncio
async def test_resolve_off_tier_never_fires(db):
    await _engine(db, label="edge simple", provider="edge", tier="simple")
    assert await tts_registry.resolve_engine(db, "off", "en") is None


@pytest.mark.asyncio
async def test_synthesize_truncates_long_text(db, monkeypatch):
    from app.modules.tts.engines import edge as edge_engine

    await _engine(db, label="edge", provider="edge", tier="simple")
    captured: dict = {}

    async def _fake_edge(api_model, language, text):
        captured["text"] = text
        return b"AUDIO", "audio/mpeg"

    monkeypatch.setattr(edge_engine, "synthesize", _fake_edge)
    long_text = "word " * 400  # 2000 chars
    result = await vo.synthesize_voice_note(db, "simple", "en", long_text)
    assert result is not None
    assert captured["text"].endswith("…")
    assert len(captured["text"]) <= vo.MAX_VOICE_CHARS + 1


@pytest.mark.asyncio
async def test_synthesize_empty_text_is_none(db):
    await _engine(db, label="edge", provider="edge", tier="simple")
    assert await vo.synthesize_voice_note(db, "simple", "en", "   ") is None


@pytest.mark.asyncio
async def test_synthesize_unknown_language_falls_back_to_none(db):
    """Edge has no voice for an unknown language — text must be sent."""
    await _engine(db, label="edge", provider="edge", tier="simple")
    assert await vo.synthesize_voice_note(db, "simple", "klingon", "hello") is None


@pytest.mark.asyncio
async def test_fish_without_key_sends_text(db):
    await _engine(db, label="fish no key", provider="fish", tier="advanced",
                  api_url="https://api.fish.audio/v1/tts", key_encrypted=None)
    assert await vo.synthesize_voice_note(db, "advanced", "en", "hello") is None


@pytest.mark.asyncio
async def test_fish_request_pins_voice_and_requests_opus(db, monkeypatch):
    """The persona must be stable: reference_id goes on EVERY request, and
    the format is Ogg/Opus — the only thing WhatsApp renders as a voice
    note. Without the pin Fish picks an arbitrary default per request (the
    changing-voice bug)."""
    import httpx

    from app.modules.channels.service import encrypt_token

    captured: dict = {}

    class _Resp:
        status_code = 200
        content = b"OggS-fake-audio"

    class _FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    await _engine(
        db, label="fish pinned", provider="fish", tier="advanced",
        api_url="https://api.fish.audio/v1/tts", api_model="s2.1-pro-free",
        reference_id="933563129e564b19a115bedd57b7406a",
        key_encrypted=encrypt_token("sk-fish-test"),
    )
    audio, mime = await vo.synthesize_voice_note(db, "advanced", "en", "hello there")

    assert (audio, mime) == (b"OggS-fake-audio", "audio/ogg")
    assert captured["json"]["reference_id"] == "933563129e564b19a115bedd57b7406a"
    assert captured["json"]["format"] == "opus"
    assert captured["json"]["sample_rate"] == 48000
    assert captured["json"]["normalize"] is True
    assert captured["headers"]["model"] == "s2.1-pro-free"
    assert captured["headers"]["Authorization"].startswith("Bearer ")


@pytest.mark.asyncio
async def test_fish_language_pin_wins_over_default(db, monkeypatch):
    """Per-language pins override the multilingual persona: a customer
    writing Urdu hears the Urdu voice, everyone else the default one."""
    import httpx

    from app.modules.channels.service import encrypt_token

    captured: dict = {}

    class _Resp:
        status_code = 200
        content = b"OggS-fake-audio"

    class _FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):
            captured["json"] = json
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    await _engine(
        db, label="fish multilang", provider="fish", tier="advanced",
        api_url="https://api.fish.audio/v1/tts", api_model="s2.1-pro-free",
        reference_id="default-voice-ref",
        language_references={"ur": "urdu-voice-ref", "ar": "arabic-voice-ref"},
        key_encrypted=encrypt_token("sk-fish-test"),
    )
    audio_ur, _ = await vo.synthesize_voice_note(db, "advanced", "ur", "salam")
    assert audio_ur
    assert captured["json"]["reference_id"] == "urdu-voice-ref"

    await vo.synthesize_voice_note(db, "advanced", "en", "hello")
    assert captured["json"]["reference_id"] == "default-voice-ref"

    await vo.synthesize_voice_note(db, "advanced", "bn", "hello")  # unpinned lang
    assert captured["json"]["reference_id"] == "default-voice-ref"


@pytest.mark.asyncio
async def test_fish_voice_catalog_slims_items(monkeypatch):
    """The admin picker gets id/title/languages/tags/likes/uses — not the
    whole fish payload (which carries covers, licensing, PVC state...)."""
    import httpx

    class _Resp:
        status_code = 200

        def json(self):
            return {
                "items": [
                    {
                        "_id": "abc123",
                        "title": "Warm Urdu Female",
                        "languages": ["ur", "en"],
                        "tags": ["female", "warm", "calm", "extra", "extra2", "extra3", "extra4"],
                        "like_count": 4210,
                        "task_count": 99000,
                        "cover_image": "https://…",  # must NOT come through
                    },
                    {"no_id": True},  # dropped: idless entries are useless
                ],
                "has_more": True,
            }

    class _FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, params=None):
            assert url == "https://api.fish.audio/model"
            assert params["page_size"] == 24
            assert params["sort_by"] == "task_count"
            assert headers["Authorization"].startswith("Bearer ")
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    out = await fish_engine.voice_catalog("sk-fish-test")
    assert out["has_more"] is True
    assert len(out["items"]) == 1
    item = out["items"][0]
    assert item == {
        "id": "abc123",
        "title": "Warm Urdu Female",
        "languages": ["ur", "en"],
        "tags": ["female", "warm", "calm", "extra", "extra2", "extra3"],
        "likes": 4210,
        "uses": 99000,
    }


@pytest.mark.asyncio
async def test_fish_voice_catalog_bad_sort_and_failure(monkeypatch):
    """Unknown sort falls back to task_count; a fish outage raises so the
    admin endpoint can surface it as a 502."""
    import httpx

    seen: dict = {}

    class _Resp:
        status_code = 200

        def json(self):
            return {"items": [], "has_more": False}

    class _FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, params=None):
            seen["sort_by"] = params["sort_by"]
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    await fish_engine.voice_catalog("k", sort_by="weird")
    assert seen["sort_by"] == "task_count"

    class _BoomClient(_FakeClient):
        async def get(self, url, headers=None, params=None):
            class _R:
                status_code = 503

            return _R()

    monkeypatch.setattr(httpx, "AsyncClient", _BoomClient)
    try:
        await fish_engine.voice_catalog("k")
        raised = False
    except ValueError:
        raised = True
    assert raised


@pytest.mark.asyncio
async def test_fish_without_pin_omits_reference_id(db, monkeypatch):
    """No pinned voice -> no reference_id field at all (Fish default), but
    the opus format request stays — quality is never config-dependent."""
    import httpx

    from app.modules.channels.service import encrypt_token

    captured: dict = {}

    class _Resp:
        status_code = 200
        content = b"OggS-fake-audio"

    class _FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):
            captured["json"] = json
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    await _engine(
        db, label="fish unpinned", provider="fish", tier="advanced",
        api_url="https://api.fish.audio/v1/tts", api_model="s2.1-pro-free",
        key_encrypted=encrypt_token("sk-fish-test"),
    )
    result = await vo.synthesize_voice_note(db, "advanced", "en", "hello")
    assert result is not None
    assert "reference_id" not in captured["json"]
    assert captured["json"]["format"] == "opus"


# ── thread_state persistence ──

@pytest.mark.asyncio
async def test_thread_state_roundtrip(db, channel_id):
    state = await tstate.get_or_create_thread_state(db, channel_id, _FROM)
    assert state is not None
    assert state.language == "en"

    await tstate.apply_classification(
        db, channel_id, _FROM, {"language": "ur", "confused": True}
    )
    await db.commit()
    state = await tstate.get_thread_state(db, channel_id, _FROM)
    assert state.language == "ur"
    assert state.confused is True
    assert state.confused_at is not None

    # No phone -> no state at all.
    assert await tstate.get_or_create_thread_state(db, channel_id, None) is None


def test_as_aware_normalizes_naive_datetimes():
    naive = datetime(2026, 1, 1, 12, 0, 0)
    aware = tstate._as_aware(naive)
    assert aware.tzinfo is not None
    assert tstate._as_aware(None) is None


@pytest.mark.asyncio
async def test_clear_confusion_resets_signal(db, channel_id):
    """A delivered voice note ends the confusion — back to text mode."""
    await tstate.apply_classification(
        db, channel_id, _FROM, {"language": "ur", "confused": True}
    )
    await db.commit()
    state = await tstate.get_thread_state(db, channel_id, _FROM)
    assert state.confused is True

    await tstate.clear_confusion(db, channel_id, _FROM)
    await db.commit()
    state = await tstate.get_thread_state(db, channel_id, _FROM)
    assert state.confused is False
    assert state.language == "ur"  # language survives the reset

    # Clearing twice is a no-op; unknown threads never raise.
    await tstate.clear_confusion(db, channel_id, _FROM)
    await tstate.clear_confusion(db, channel_id, "19998887777")


# ── lead action worker: durable follow-ups, zero LLM ──

def _test_session_factory():
    return async_sessionmaker(TEST_ENGINE, class_=AsyncSession, expire_on_commit=False)


async def _seed_lead(db, *, guard_id="wamid-guard-1", attempt=1, language="en",
                     question="What do you need?", opt_out=False,
                     stage="follow_up", inbound_age=300):
    """Full tenant + open lead + due action, WhatsApp-flavored. The seeded
    inbound is recent enough that Meta's 24h window is open."""
    from app.modules.users.models import User

    uid = f"lead-user-{uuid.uuid4().hex[:8]}"
    db.add(User(
        id=uid, first_name="L", last_name="E",
        email=f"{uid}@example.com", password_hash="x",
        response_style="concise", voice_replies="off",
        # Quiet hours OFF (start == end disables the window). These tests
        # exercise the attempt/send/cancel rules, not the scheduler, and the
        # default window is 22:00-08:00 tenant time -- so on any CI run
        # between 22:00 and 08:00 every seeded action was silently rescheduled
        # to 08:00 and the suite failed on wall-clock time rather than on
        # logic. Pinned here so the result does not depend on when it runs.
        lead_settings={"quiet_start_hour": 0, "quiet_end_hour": 0},
    ))
    channel = Channel(
        id=f"lead-channel-{uuid.uuid4().hex[:8]}", user_id=uid,
        platform="whatsapp", platform_user_id=_PHONE_ID,
        display_name="Lead Test", status="active",
    )
    db.add(channel)
    await db.flush()
    conn = MetaConnection(
        id=str(uuid.uuid4()), tenant_id=uid, provider="whatsapp",
        access_token_encrypted=_encrypt("tok"), status="active",
    )
    db.add(conn)
    await db.flush()
    db.add(MetaAsset(
        id=str(uuid.uuid4()), tenant_id=uid, connection_id=conn.id,
        provider="whatsapp", asset_type="phone_number",
        external_asset_id=_PHONE_ID, phone="+1555", active=True,
    ))
    lead = Lead(
        id=str(uuid.uuid4()), tenant_id=uid, channel_id=channel.id,
        platform="whatsapp", contact_id=_FROM, stage=stage,
        language=language, opt_out=opt_out,
    )
    db.add(lead)
    await db.flush()
    db.add(ChannelMessage(
        id=str(uuid.uuid4()), channel_id=channel.id, direction="inbound",
        platform_message_id=guard_id,
        content="i want shawarma", status="delivered", contact_phone=_FROM,
        contact_phone_hash=hash_contact_phone(_FROM),
        created_at=datetime.now(timezone.utc) - timedelta(seconds=inbound_age),
    ))
    db.add(LeadAction(
        id=str(uuid.uuid4()), tenant_id=uid, lead_id=lead.id,
        channel_id=channel.id, contact_id=_FROM, platform="whatsapp",
        attempt=attempt, question=question, language=language,
        guard_message_id=guard_id,
        due_at=datetime.now(timezone.utc) - timedelta(seconds=5),
    ))
    await db.commit()
    return channel


def _encrypt(value: str) -> str:
    from app.modules.channels.meta.credentials import encrypt_credential

    return encrypt_credential(value)


class _FakeWaAdapter:
    """Stands in for the WhatsApp adapter inside the lead action worker."""
    sent: list[str] = []
    error: Exception | None = None

    async def send_text_message(self, phone_number_id, token, to, text, **kwargs):
        if _FakeWaAdapter.error is not None:
            raise _FakeWaAdapter.error
        _FakeWaAdapter.sent.append(text)
        return f"wamp-{len(_FakeWaAdapter.sent)}"


@pytest.fixture(autouse=True)
def _reset_fake_adapter():
    _FakeWaAdapter.sent = []
    _FakeWaAdapter.error = None
    yield
    _FakeWaAdapter.sent = []
    _FakeWaAdapter.error = None


def _wire_worker(monkeypatch):
    from app.modules.channels.meta import lead_action_worker as law
    from app.modules.channels.meta import service as meta_service

    monkeypatch.setattr(law, "async_session", _test_session_factory())
    monkeypatch.setattr(meta_service, "get_adapter", lambda name: _FakeWaAdapter())


async def _process():
    from app.modules.channels.meta import lead_action_worker as law

    return await law.process_due_actions()


async def _action_rows():
    async with _test_session_factory()() as s:
        return (await s.execute(
            select(LeadAction).order_by(LeadAction.attempt)
        )).scalars().all()


def _aware(dt):
    """SQLite reads back naive datetimes; normalize for comparisons."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_lead_followup_sends_and_arms_next_attempt(db, monkeypatch):
    await _seed_lead(db)
    _wire_worker(monkeypatch)

    assert await _process() == 1
    assert len(_FakeWaAdapter.sent) == 1
    # The nudge is the deterministic template over the stored question —
    # no LLM produced it.
    assert "what do you need" in _FakeWaAdapter.sent[0].lower()
    # The nudge landed in the inbox as an outbound row.
    async with _test_session_factory()() as s:
        outs = (await s.execute(
            select(ChannelMessage).where(ChannelMessage.direction == "outbound")
        )).scalars().all()
    assert len(outs) == 1 and outs[0].status == "sent"

    rows = await _action_rows()
    assert [r.status for r in rows] == ["sent", "pending"]
    assert rows[1].attempt == 2
    assert rows[1].guard_message_id == rows[0].guard_message_id
    # Attempt 2 waits ~24h, not minutes.
    assert rows[1].due_at - rows[0].sent_at >= timedelta(hours=23)

    # Not due yet → a second poll sends nothing, sends once per action.
    assert await _process() == 0
    assert len(_FakeWaAdapter.sent) == 1


@pytest.mark.asyncio
async def test_lead_followup_attempt_cap_stops_the_sequence(db, monkeypatch):
    await _seed_lead(db, attempt=3)
    _wire_worker(monkeypatch)

    assert await _process() == 1
    rows = await _action_rows()
    assert [r.status for r in rows] == ["sent"]  # final attempt: no attempt 4
    assert rows[0].status == "sent"


@pytest.mark.asyncio
async def test_lead_followup_cancelled_when_customer_replied(db, monkeypatch):
    """A newer inbound than the guard always wins — the nudge is stale."""
    channel = await _seed_lead(db, guard_id="wamid-guard-1")
    async with _test_session_factory()() as s:
        s.add(ChannelMessage(
            id=str(uuid.uuid4()), channel_id=channel.id, direction="inbound",
            platform_message_id="wamid-newer", content="yes please",
            status="delivered", contact_phone=_FROM,
            contact_phone_hash=hash_contact_phone(_FROM),
            created_at=datetime.now(timezone.utc) - timedelta(seconds=30),
        ))
        await s.commit()

    _wire_worker(monkeypatch)
    assert await _process() == 1
    assert _FakeWaAdapter.sent == []
    rows = await _action_rows()
    assert rows[0].status == "cancelled"
    assert rows[0].ineligible_reason == "answered"


@pytest.mark.asyncio
async def test_lead_followup_window_closed_is_ineligible(db, monkeypatch):
    # The guard inbound is 25h old: Meta's 24h free-form window is shut.
    await _seed_lead(db, inbound_age=25 * 3600)
    _wire_worker(monkeypatch)

    assert await _process() == 1
    assert _FakeWaAdapter.sent == []
    rows = await _action_rows()
    assert rows[0].status == "ineligible"
    assert rows[0].ineligible_reason == "window_closed"


@pytest.mark.asyncio
async def test_lead_followup_opt_out_never_sends(db, monkeypatch):
    await _seed_lead(db, opt_out=True)
    _wire_worker(monkeypatch)

    assert await _process() == 1
    assert _FakeWaAdapter.sent == []
    rows = await _action_rows()
    assert rows[0].status == "ineligible"
    assert rows[0].ineligible_reason == "opt_out"


@pytest.mark.asyncio
async def test_lead_followup_permanent_failure_stops_the_attempt(db, monkeypatch):
    from app.modules.channels.meta.providers.base import MetaAPIError

    await _seed_lead(db)
    _FakeWaAdapter.error = MetaAPIError("bad request", status_code=400)
    _wire_worker(monkeypatch)

    assert await _process() == 1
    rows = await _action_rows()
    assert rows[0].status == "failed"
    assert rows[0].error_category == "permanent"
    # A permanent failure never re-arms a later attempt either.
    assert await _process() == 0
    assert _FakeWaAdapter.sent == []


@pytest.mark.asyncio
async def test_lead_followup_transient_failure_backs_off_then_sends(db, monkeypatch):
    from app.modules.channels.meta.providers.base import MetaAPIError

    await _seed_lead(db)
    _FakeWaAdapter.error = MetaAPIError("upstream 502", status_code=502)
    _wire_worker(monkeypatch)

    assert await _process() == 1
    rows = await _action_rows()
    assert rows[0].status == "pending"  # nothing burned
    assert rows[0].error_category == "transient"
    assert _aware(rows[0].due_at) > datetime.now(timezone.utc)
    assert _FakeWaAdapter.sent == []

    # Recovered: the SAME attempt goes out after the backoff.
    _FakeWaAdapter.error = None
    async with _test_session_factory()() as s:
        row = (await s.execute(select(LeadAction))).scalar_one()
        row.due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await s.commit()
    assert await _process() == 1
    assert len(_FakeWaAdapter.sent) == 1
    rows = await _action_rows()
    assert rows[0].status == "sent"


@pytest.mark.asyncio
async def test_lead_followup_ambiguous_timeout_is_never_resent(db, monkeypatch):
    import httpx as _httpx

    await _seed_lead(db)
    _FakeWaAdapter.error = _httpx.ReadTimeout("timed out")
    _wire_worker(monkeypatch)

    assert await _process() == 1
    rows = await _action_rows()
    assert rows[0].status == "ambiguous"
    assert rows[0].error_category == "ambiguous"
    # Even re-polled, an ambiguous action is never retried: the provider
    # may have delivered it and a resend would double-text the customer.
    assert await _process() == 0
    assert _FakeWaAdapter.sent == []


@pytest.mark.asyncio
async def test_lead_followup_quiet_hours_defer_without_burn(db, monkeypatch):
    from app.modules.users.models import User

    await _seed_lead(db)
    # A 12-hour quiet window around "now". The action is timestamped a few
    # seconds before this setup, so a two-hour window starting at the current
    # hour can race the 22:59 -> 23:00 UTC boundary and leave the due_at just
    # outside the window. +/-6 hours covers both timestamps at every boundary.
    async with _test_session_factory()() as s:
        user = (await s.execute(select(User))).scalar_one()
        hour = datetime.now(timezone.utc).hour
        user.lead_settings = {
            "quiet_start_hour": (hour - 6) % 24,
            "quiet_end_hour": (hour + 6) % 24,
            "timezone": "UTC",
        }
        await s.commit()

    _wire_worker(monkeypatch)
    assert await _process() == 1
    assert _FakeWaAdapter.sent == []
    rows = await _action_rows()
    assert rows[0].status == "pending"  # deferred, attempt NOT burned
    assert _aware(rows[0].due_at) > datetime.now(timezone.utc)


# ── consumer: the voice branch + follow-up arming ──

class _VoiceAdapter:
    def __init__(self, fail_voice=False):
        self.sent: list[str] = []
        self.voices: list[str] = []
        self.voice_flags: list[bool] = []
        self.typing: list[str] = []
        self._fail_voice = fail_voice

    async def send_text_message(self, phone_number_id, token, to, text, **kwargs):
        self.sent.append(text)
        return f"wamp-{len(self.sent)}"

    async def upload_media(self, phone_number_id, token, data, mime_type):
        assert data  # real audio bytes expected
        assert mime_type.startswith("audio/")
        return "media-123"

    async def send_voice_note(self, phone_number_id, token, to, media_id,
                              voice: bool = True):
        if self._fail_voice:
            from app.modules.channels.meta.providers.base import MetaAPIError

            raise MetaAPIError("media error", status_code=500)
        self.voices.append(media_id)
        self.voice_flags.append(voice)
        return "wampv-1"

    async def send_typing_indicator(self, phone_number_id, token, message_id):
        self.typing.append(message_id)
        return True


async def _seed_voice_tenant(db, user_id, *, voice_replies):
    from app.modules.users.models import User

    db.add(User(
        id=user_id, first_name="Test", last_name="Owner",
        email=f"{user_id}@example.com", password_hash="x",
        response_style="concise", voice_replies=voice_replies,
    ))
    conn = MetaConnection(
        id=str(uuid.uuid4()), tenant_id=user_id, provider="whatsapp",
        access_token_encrypted=_encrypt("tok"), status="active",
    )
    db.add(conn)
    await db.flush()
    db.add(MetaAsset(
        id=str(uuid.uuid4()), tenant_id=user_id, connection_id=conn.id,
        provider="whatsapp", asset_type="phone_number",
        external_asset_id=_PHONE_ID, phone="+1555", active=True,
    ))
    # Existing conversation: the first-contact language picker would otherwise
    # intercept "hi" and send the three buttons instead of the voice reply.
    channel = Channel(
        id=str(uuid.uuid4()), user_id=user_id, platform="whatsapp",
        platform_user_id=_PHONE_ID, display_name="Voice Test", status="active",
    )
    db.add(channel)
    await db.flush()
    db.add(WhatsAppThreadState(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        contact_phone=encrypt_contact_phone(_FROM),
        contact_phone_hash=hash_contact_phone(_FROM),
        language="en",
        preferred_language="en",
    ))
    await db.commit()


def _wire_voice_consumer(monkeypatch, adapter, *, reply, confused, language,
                         voice_result):
    from app.modules.channels.meta import consumer as meta_consumer
    from app.modules.channels.meta import thread_stats as ts_mod
    from app.modules.channels.meta import voice as vo_mod
    from app.modules.channels.meta import service as meta_service

    monkeypatch.setattr(meta_consumer, "async_session", _test_session_factory())

    async def _stats(db, channel_id_, contact_phone):
        return {"language": language, "confused": confused,
                "awaiting_user": False}

    monkeypatch.setattr(ts_mod, "classify_thread", _stats)

    async def _synth(db, tier, language_, text, tenant_id=None, **kwargs):
        return voice_result

    monkeypatch.setattr(vo_mod, "synthesize_voice_note", _synth)

    async def _gen(db, channel, tenant_id, text, **kw):
        # **kwargs absorbs `context` (review handoff) and `contact`
        # (per-conversation scoping), both passed by the consumer.
        return reply

    monkeypatch.setattr(meta_consumer, "_generate_reply", _gen)
    monkeypatch.setattr(meta_service, "get_adapter", lambda name: adapter)

    async def _fake_sleep(seconds):
        pass

    monkeypatch.setattr(meta_consumer.asyncio, "sleep", _fake_sleep)


def _event(inbound_text: str = "what?? i dont get it"):
    """Build the inbound webhook pair.

    `inbound_text` is parameterised because schedule_followup now refuses
    unqualified leads: a follow-up is only armed for a lead that showed
    buying intent, so the tests that assert an action exists pass text that
    qualifies. Tests about voice/confusion care only about the reply, and keep
    the default.
    """
    return ({"external_asset_id": _PHONE_ID, "external_event_id": _WAMID},
            {"from": _FROM, "text": inbound_text, "msg_type": "text"})


async def _thread_state_for(channel_phone=_FROM):
    async with _test_session_factory()() as s:
        rows = (await s.execute(select(WhatsAppThreadState))).scalars().all()
        return rows


@pytest.mark.asyncio
async def test_consumer_confused_advanced_sends_voice_note(db, user_id, monkeypatch):
    await _seed_voice_tenant(db, user_id, voice_replies="advanced")
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="No problem! Let me explain it out loud for you.",
        confused=True, language="ur", voice_result=(b"OggS-fake", "audio/ogg"),
    )

    event, data = _event()
    await meta_consumer._handle_message_received(event, data)

    assert adapter.typing == [_WAMID]  # typing dots shown while preparing
    assert adapter.voices == ["media-123"]
    assert adapter.voice_flags == [True]  # ogg goes out as a REAL voice note
    assert adapter.sent == []  # voice replaced the text reply entirely
    rows = await _outbound_rows()
    assert len(rows) == 1
    assert rows[0].content_type == "audio"
    assert rows[0].status == "sent"
    assert decrypt_message_content(rows[0].content) == "No problem! Let me explain it out loud for you."

    # The voice note is the remedy: confusion is cleared, the AI is back in
    # text mode until genuinely fresh confusion appears.
    states = await _thread_state_for()
    assert states[0].confused is False


@pytest.mark.asyncio
async def test_consumer_voice_reply_stores_audio_for_inbox_playback(
    db, user_id, monkeypatch
):
    await _seed_voice_tenant(db, user_id, voice_replies="advanced")
    stored: dict = {}
    monkeypatch.setattr(
        "app.core.storage.put_doc",
        lambda bucket, key, data: stored.setdefault((bucket, key), data),
    )
    events: list[dict] = []

    async def _pub(tenant_id, event):
        events.append(event)

    monkeypatch.setattr(
        "app.modules.channels.realtime.publish_inbox_event", _pub
    )
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="No problem! Let me explain it out loud for you.",
        confused=True, language="ur", voice_result=(b"OggS-fake", "audio/ogg"),
    )

    event, data = _event()
    await meta_consumer._handle_message_received(event, data)

    rows = await _outbound_rows()
    row = rows[-1]
    assert row.content_type == "audio"
    assert row.media_key == f"{row.id}.ogg"
    assert row.media_mime_type == "audio/ogg"
    assert row.media_filename == "voice-note.ogg"
    assert stored[(f"inbox-{user_id}", row.media_key)] == b"OggS-fake"
    audio_events = [
        e for e in events if e.get("type") == "message" and e.get("id") == row.id
    ]
    assert audio_events
    assert audio_events[-1]["media_url"] == f"/api/v1/inbox/media/{row.id}"
    assert audio_events[-1]["media_mime_type"] == "audio/ogg"


@pytest.mark.asyncio
async def test_consumer_inbound_voice_is_stored_and_transcribed_once(
    db, user_id, monkeypatch, tmp_path
):
    from app.config import settings

    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "S3_DOCS_BUCKET", "")
    monkeypatch.setattr(settings, "AWS_S3_BUCKET", "")
    monkeypatch.setattr(settings, "GCS_PRIVATE_BUCKET", "")
    await _seed_voice_tenant(db, user_id, voice_replies="off")
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter, reply="Sure, we are open 9 to 5.",
        confused=False, language="en", voice_result=None,
    )
    downloads: list[str] = []

    async def _download(media_id, token, **kwargs):
        downloads.append(media_id)
        return b"OggS-fake-voice", "audio/ogg; codecs=opus"

    monkeypatch.setattr(
        "app.modules.channels.meta.media.download_whatsapp_media", _download
    )

    async def _transcribe(audio, **kwargs):
        assert audio == b"OggS-fake-voice"
        assert kwargs["content_type"] == "audio/ogg"
        return {
            "text": "What are your hours?", "language": "en", "duration_ms": 2500,
        }

    monkeypatch.setattr("app.modules.stt.provider.transcribe_bytes", _transcribe)
    events: list[dict] = []

    async def _pub(tenant_id, event):
        events.append(event)

    monkeypatch.setattr(
        "app.modules.channels.realtime.publish_inbox_event", _pub
    )

    event = {"external_asset_id": _PHONE_ID, "external_event_id": "wamid-voice-in-1"}
    data = {
        "from": _FROM, "msg_type": "audio", "text": None,
        "media": {
            "id": "media-voice-1", "mime_type": "audio/ogg; codecs=opus",
            "voice": True,
        },
    }
    await meta_consumer._handle_message_received(event, data)

    assert downloads == ["media-voice-1"]  # stored once, reused for ASR
    async with _test_session_factory()() as session:
        inbound = (
            await session.execute(
                select(ChannelMessage).where(
                    ChannelMessage.platform_message_id == "wamid-voice-in-1"
                )
            )
        ).scalars().one()
    assert inbound.content_type == "audio"
    assert decrypt_message_content(inbound.content) == "What are your hours?"
    assert inbound.media_key == f"{inbound.id}.ogg"
    assert inbound.media_mime_type == "audio/ogg"
    assert inbound.media_filename == "voice-note.ogg"
    stored = tmp_path / f"inbox-{user_id}" / inbound.media_key
    assert stored.read_bytes() == b"OggS-fake-voice"
    inbound_events = [
        e for e in events if e.get("type") == "message" and e.get("id") == inbound.id
    ]
    assert inbound_events
    assert inbound_events[0]["media_url"] == f"/api/v1/inbox/media/{inbound.id}"


@pytest.mark.asyncio
async def test_consumer_stale_webhook_is_stored_but_never_answered(db, user_id, monkeypatch):
    """Redelivered / backlogged webhooks (Meta retry, outbox drain after a
    downtime window) keep their inbox row — but the AI must not answer a
    message from hours ago: the conversation has already moved on."""
    await _seed_voice_tenant(db, user_id, voice_replies="advanced")
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="Should never be sent", confused=False, language="en",
        voice_result=None,
    )

    event, data = _event()
    event["occurred_at"] = (datetime.now(timezone.utc) - timedelta(hours=20)).isoformat()
    await meta_consumer._handle_message_received(event, data)

    # No typing dots, no generation, no send — history only.
    assert adapter.typing == []
    assert adapter.sent == []
    assert await _outbound_rows() == []
    async with _test_session_factory()() as session:
        inbound = (
            await session.execute(
                select(ChannelMessage).where(ChannelMessage.direction == "inbound")
            )
        ).scalars().all()
    assert len(inbound) == 1


@pytest.mark.asyncio
async def test_consumer_non_ogg_audio_sends_as_plain_media(db, user_id, monkeypatch):
    """Without Ogg/Opus the audio cannot be a voice note — it still goes out,
    just with the voice flag off (media bubble instead of mic bubble)."""
    await _seed_voice_tenant(db, user_id, voice_replies="advanced")
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="No problem! Let me explain it out loud for you.",
        confused=True, language="ur", voice_result=(b"FAKEAUDIO", "audio/mpeg"),
    )
    # ffmpeg absent (CI) — conversion impossible, flag must be False.
    import shutil as _shutil

    monkeypatch.setattr(_shutil, "which", lambda name: None)

    event, data = _event()
    await meta_consumer._handle_message_received(event, data)

    assert adapter.voices == ["media-123"]
    assert adapter.voice_flags == [False]  # media bubble, not a voice note
    assert adapter.sent == []
    rows = await _outbound_rows()
    assert rows[0].content_type == "audio"  # audio still wins over no reply


@pytest.mark.asyncio
async def test_consumer_voice_failure_falls_back_to_text(db, user_id, monkeypatch):
    await _seed_voice_tenant(db, user_id, voice_replies="advanced")
    adapter = _VoiceAdapter(fail_voice=True)
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="No problem! Let me explain it out loud for you.",
        confused=True, language="ur", voice_result=(b"FAKEAUDIO", "audio/mpeg"),
    )

    event, data = _event()
    await meta_consumer._handle_message_received(event, data)

    # Upload+send blew up -> the customer still gets the text reply.
    assert adapter.voices == []
    assert len(adapter.sent) == 1
    rows = await _outbound_rows()
    assert [r.content_type for r in rows] == ["text"]


@pytest.mark.asyncio
async def test_consumer_voice_unavailable_falls_back_to_text(db, user_id, monkeypatch):
    await _seed_voice_tenant(db, user_id, voice_replies="advanced")
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="No problem! Let me explain it out loud for you.",
        confused=True, language="klingon", voice_result=None,
    )

    event, data = _event()
    await meta_consumer._handle_message_received(event, data)

    assert adapter.voices == []
    assert len(adapter.sent) == 1


@pytest.mark.asyncio
async def test_consumer_confused_but_tier_off_sends_text(db, user_id, monkeypatch):
    await _seed_voice_tenant(db, user_id, voice_replies="off")
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter,
        reply="No problem! Let me explain it again in text.",
        confused=True, language="ur", voice_result=(b"FAKEAUDIO", "audio/mpeg"),
    )

    event, data = _event()
    await meta_consumer._handle_message_received(event, data)

    assert adapter.voices == []
    assert len(adapter.sent) == 1


@pytest.mark.asyncio
async def test_consumer_schedules_lead_followup_only_for_questions(db, user_id, monkeypatch):
    await _seed_voice_tenant(db, user_id, voice_replies="off")

    # Reply ends with a question -> durable lead action armed, lead created.
    # Inbound text carries buying intent so the lead qualifies; schedule_followup
    # refuses unqualified leads, and this test is about the question-mark gate.
    adapter = _VoiceAdapter()
    _wire_voice_consumer(
        monkeypatch, adapter, reply="Sure — what kind of shawarma?",
        confused=False, language="en", voice_result=None,
    )
    event, data = _event("how much for 50 boxes?")
    await meta_consumer._handle_message_received(event, data)

    async with _test_session_factory()() as s:
        actions = (await s.execute(select(LeadAction))).scalars().all()
        leads = (await s.execute(select(Lead))).scalars().all()
    assert len(actions) == 1
    assert actions[0].status == "pending"
    assert actions[0].guard_message_id == _WAMID
    assert len(leads) == 1
    assert leads[0].stage == "follow_up"

    # A statement reply -> no new action; and the customer's inbound
    # ("ok chicken") already cancelled the armed one.
    #
    # Reuse the adapter: the mock derives the provider message id from the
    # number of sends on the instance. A fresh instance would restart at
    # "wamp-1" and collide with the first reply under the partial unique
    # index on channel_messages.platform_message_id (real provider ids are
    # globally unique).
    _wire_voice_consumer(
        monkeypatch, adapter, reply="Great, your order is confirmed.",
        confused=False, language="en", voice_result=None,
    )
    event2 = ({"external_asset_id": _PHONE_ID, "external_event_id": _WAMID + "2"},
              {"from": _FROM, "text": "ok chicken", "msg_type": "text"})
    await meta_consumer._handle_message_received(event2[0], event2[1])

    async with _test_session_factory()() as s:
        actions = (await s.execute(select(LeadAction))).scalars().all()
    assert [a.status for a in actions] == ["cancelled"]
    assert actions[0].ineligible_reason == "answered"


# ── API: tenant voice-replies endpoint + admin voice engines ──

async def _make_user(db, user_id, **fields):
    from app.modules.users.models import User

    db.add(User(
        id=user_id, first_name="Test", last_name="Owner",
        email=f"{user_id}@example.com", password_hash="x", **fields,
    ))
    await db.commit()


@pytest.mark.asyncio
async def test_voice_replies_endpoint(db, user_id, client):
    await _make_user(db, user_id)

    resp = client.put("/api/v1/profile/voice-replies", json={"voice_replies": "advanced"})
    assert resp.status_code == 200
    assert resp.json()["voice_replies"] == "advanced"

    resp = client.get("/api/v1/profile")
    assert resp.status_code == 200
    assert resp.json()["voice_replies"] == "advanced"

    resp = client.put("/api/v1/profile/voice-replies", json={"voice_replies": "loud"})
    assert resp.status_code == 422


# Admin endpoint tests reuse the established admin login pattern.
TEST_ADMIN_HASH = "$2b$04$JYhUM7dKG7CjHsWtPoyNvuHgI.uZcJoMA8JruWs3DhtQxc2susyAy"
_HOST = {"host": "localhost"}


@pytest.fixture
def admin_headers(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ADMIN_PASSWORD_HASH", TEST_ADMIN_HASH)
    r = client.post(
        "/api/v1/admin/login",
        json={"username": "admin", "password": "test-admin-pass"},
        headers=_HOST,
    )
    assert r.status_code == 200
    return {**_HOST, "X-Requested-With": "XMLHttpRequest"}


@pytest.mark.asyncio
async def test_admin_voice_engine_lifecycle(db, client, admin_headers):
    from app.modules.tts.models import VoiceModelConfig

    # Empty to start (tables are created fresh in tests, no seeds).
    r = client.get("/api/v1/admin/voice-engines", headers=admin_headers)
    assert r.status_code == 200
    assert r.json() == []

    # Create with a key: has_key=true, the key VALUE never comes back.
    r = client.post("/api/v1/admin/voice-engines", headers=admin_headers, json={
        "label": "Fish Audio (advanced)", "provider": "fish", "tier": "advanced",
        "api_url": "https://api.fish.audio/v1/tts", "api_model": "s2.1-pro-free",
        "languages": "*", "api_key": "sk-fish-test",
    })
    assert r.status_code == 201
    body = r.json()
    engine_id = body["id"]
    assert body["has_key"] is True
    assert "sk-fish-test" not in json.dumps(body)

    row = (await db.execute(
        select(VoiceModelConfig).where(VoiceModelConfig.id == engine_id)
    )).scalar_one()
    assert row.key_encrypted and "sk-fish-test" not in row.key_encrypted

    # Update without api_key: the stored key survives.
    r = client.put(f"/api/v1/admin/voice-engines/{engine_id}", headers=admin_headers, json={
        "label": "Fish Audio (advanced)", "provider": "fish", "tier": "advanced",
        "api_url": "https://api.fish.audio/v1/tts", "api_model": "s2.1-pro-free",
        "languages": "*",
    })
    assert r.status_code == 200
    assert r.json()["has_key"] is True

    # Empty api_key clears it.
    r = client.put(f"/api/v1/admin/voice-engines/{engine_id}", headers=admin_headers, json={
        "label": "Fish Audio (advanced)", "provider": "fish", "tier": "advanced",
        "api_url": "https://api.fish.audio/v1/tts", "api_model": "s2.1-pro-free",
        "languages": "*", "api_key": "",
    })
    assert r.status_code == 200
    assert r.json()["has_key"] is False

    # Unknown id -> 404.
    r = client.put("/api/v1/admin/voice-engines/nope", headers=admin_headers, json={
        "label": "x", "provider": "fish", "tier": "advanced",
    })
    assert r.status_code == 404

    # Unauthenticated access is refused.
    r = client.get("/api/v1/admin/voice-engines", headers=_HOST)
    assert r.status_code in (401, 403)


@pytest.mark.asyncio
async def test_admin_voice_engine_delete_and_test(db, client, admin_headers, monkeypatch):
    from app.modules.tts.models import VoiceModelConfig

    r = client.post("/api/v1/admin/voice-engines", headers=admin_headers, json={
        "label": "Fish test", "provider": "fish", "tier": "advanced",
        "api_url": "https://api.fish.audio/v1/tts", "api_model": "s2.1-pro-free",
        "languages": "*", "api_key": "sk-fish-test",
    })
    engine_id = r.json()["id"]

    # Test endpoint reports a real synthesis through this exact engine.
    real_fish = fish_engine.synthesize

    async def _fake_fish(engine, text, language="en"):
        assert engine.api_model == "s2.1-pro-free"
        return b"FAKEAUDIO", "audio/mpeg"

    monkeypatch.setattr(fish_engine, "synthesize", _fake_fish)
    r = client.post(f"/api/v1/admin/voice-engines/{engine_id}/test", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "audio/mpeg" in body["detail"]

    # Missing key -> the probe explains it instead of pretending success.
    monkeypatch.setattr(fish_engine, "synthesize", real_fish)

    # Missing key -> the probe explains it instead of pretending success.
    r = client.put(f"/api/v1/admin/voice-engines/{engine_id}", headers=admin_headers, json={
        "label": "Fish test", "provider": "fish", "tier": "advanced",
        "api_url": "https://api.fish.audio/v1/tts", "api_model": "s2.1-pro-free",
        "languages": "*", "api_key": "",
    })
    assert r.json()["has_key"] is False
    r = client.post(f"/api/v1/admin/voice-engines/{engine_id}/test", headers=admin_headers)
    body = r.json()
    assert body["ok"] is False
    assert "key" in body["detail"].lower()

    # Delete removes the row; a second delete 404s.
    r = client.delete(f"/api/v1/admin/voice-engines/{engine_id}", headers=admin_headers)
    assert r.status_code == 204
    row = (await db.execute(
        select(VoiceModelConfig).where(VoiceModelConfig.id == engine_id)
    )).scalar_one_or_none()
    assert row is None
    r = client.delete(f"/api/v1/admin/voice-engines/{engine_id}", headers=admin_headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_admin_voice_language_pins_roundtrip(db, client, admin_headers):
    """Per-language pins persist (normalized), and a language without one
    falls back to the multilingual voice — that's the resolution contract."""
    from app.modules.tts.models import VoiceModelConfig

    r = client.post("/api/v1/admin/voice-engines", headers=admin_headers, json={
        "label": "Fish multilingual", "provider": "fish", "tier": "advanced",
        "api_model": "s2.1-pro-free", "reference_id": "default-ref",
        "language_references": {"Urdu": " urdu-ref ", "ar": "arabic-ref", "": "dropped"},
        "api_key": "sk-fish-test",
    })
    assert r.status_code == 201
    body = r.json()
    # Keys are lowercased/trimmed; empty keys and values are dropped.
    assert body["language_references"] == {"urdu": "urdu-ref", "ar": "arabic-ref"}
    engine_id = body["id"]

    # Update can clear them with null; has_key survives.
    r = client.put(f"/api/v1/admin/voice-engines/{engine_id}", headers=admin_headers, json={
        "label": "Fish multilingual", "provider": "fish", "tier": "advanced",
        "reference_id": "default-ref", "language_references": None,
    })
    assert r.status_code == 200
    assert r.json()["language_references"] is None
    assert r.json()["has_key"] is True

    # More than 8 pins is refused.
    r = client.post("/api/v1/admin/voice-engines", headers=admin_headers, json={
        "label": "too many", "provider": "fish", "tier": "advanced",
        "language_references": {f"l{i}": "ref" for i in range(9)},
    })
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_admin_fish_voice_catalog_endpoint(db, client, admin_headers, monkeypatch):
    """The voice library needs a fish engine with a key; with one, it serves
    the slimmed catalog (key value never leaves the server)."""

    # No fish engine with a key yet -> actionable 400.
    r = client.get("/api/v1/admin/voice-engines/fish-voices", headers=admin_headers)
    assert r.status_code == 400
    assert "key" in r.json()["detail"].lower()

    await _engine(
        db, label="fish keyed", provider="fish", tier="advanced",
        key_encrypted=_encrypt("sk-fish-test"),
    )

    async def _fake_catalog(api_key, sort_by="task_count", page=1):
        # The endpoint decrypts the stored key before calling — the fake
        # asserts material flowed through, without exposing it anywhere.
        assert api_key
        return {"items": [{"id": "abc", "title": "V", "languages": ["en"],
                           "tags": [], "likes": 1, "uses": 2}], "has_more": False}

    monkeypatch.setattr(fish_engine, "voice_catalog", _fake_catalog)
    r = client.get("/api/v1/admin/voice-engines/fish-voices?sort_by=score&page=2",
                   headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["items"][0]["id"] == "abc"

    # Fish outage -> 502 with a readable reason, never a stack trace.
    async def _boom(api_key, sort_by="task_count", page=1):
        raise ValueError("fish.audio catalog failed (503)")

    monkeypatch.setattr(fish_engine, "voice_catalog", _boom)
    r = client.get("/api/v1/admin/voice-engines/fish-voices", headers=admin_headers)
    assert r.status_code == 502
    assert "Fish Audio rejected" in r.json()["detail"]
    assert "503" not in r.json()["detail"]


async def _outbound_rows():
    async with _test_session_factory()() as session:
        return list(
            (
                await session.execute(
                    select(ChannelMessage)
                    .where(ChannelMessage.direction == "outbound")
                    .order_by(ChannelMessage.created_at)
                )
            )
            .scalars()
            .all()
        )
