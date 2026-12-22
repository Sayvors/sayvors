"""Phase 3 guards: reply-path helpers reuse the one tenant/thread read."""
from types import SimpleNamespace

import pytest

from app.modules.channels.meta import consumer
from app.modules.channels.meta.thread_state import apply_classification
from app.modules.channels.models import WhatsAppThreadState


@pytest.mark.asyncio
async def test_load_chat_settings_uses_preloaded_tenant_row_without_query():
    user = SimpleNamespace(
        chat_settings={"temperature": 0.9, "lint_enabled": False}
    )

    class _NoDB:
        async def execute(self, *args, **kwargs):
            raise AssertionError("preloaded user must avoid the DB read")

    settings = await consumer._load_chat_settings(
        _NoDB(), "tenant-1", user=user
    )
    assert settings == {"temperature": 0.9, "lint_enabled": False}


@pytest.mark.asyncio
async def test_typing_indicator_uses_preloaded_value_without_session(monkeypatch):
    def _no_session():
        raise AssertionError("preloaded typing flag must not open a session")

    monkeypatch.setattr(consumer, "async_session", _no_session)
    assert (
        await consumer._typing_indicator_enabled("tenant-1", preloaded=False)
        is False
    )
    assert (
        await consumer._typing_indicator_enabled("tenant-1", preloaded=True)
        is True
    )


@pytest.mark.asyncio
async def test_apply_classification_reuses_supplied_state():
    state = WhatsAppThreadState(
        id="state-reuse-1",
        channel_id="chan-1",
        contact_phone="enc",
        contact_phone_hash="hash",
    )
    added = []

    class _FakeDB:
        def add(self, obj):
            added.append(obj)

    result = await apply_classification(
        _FakeDB(),
        "chan-1",
        "+1555",
        {"language": "ar", "confused": True},
        state=state,
    )

    assert result is state
    assert state.language == "ar"
    assert state.confused is True
    assert state.confused_at is not None
    assert added == [state]
