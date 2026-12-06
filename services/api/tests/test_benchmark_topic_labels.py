"""Arabic topic labels: AI translation, cache, negative backoff and warmer."""
import json
import uuid

import pytest

from app.modules.benchmark import topics
from app.modules.benchmark.models import FocusedKeyword

pytestmark = pytest.mark.asyncio


class _Cache:
    def __init__(self):
        self.values: dict[str, str] = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ttl=None):
        self.values[key] = value


@pytest.fixture
def cache(monkeypatch):
    store = _Cache()
    monkeypatch.setattr(topics, "cache_get", store.get)
    monkeypatch.setattr(topics, "cache_set", store.set)
    return store


class _Resp:
    def __init__(self, content: str):
        self.content = content


async def test_translates_missing_and_caches(db, cache, monkeypatch):
    async def fake_model(_db):
        return object()

    async def fake_complete(**kwargs):
        return _Resp(json.dumps({"Parking": "موقف سيارات"}))

    import app.modules.llm.gateway as gateway

    monkeypatch.setattr(gateway, "resolve_tenant_model", fake_model)
    monkeypatch.setattr(gateway, "complete", fake_complete)

    out = await topics.translate_topic_keywords_with_llm(db, "tenant-1", ["Parking"])

    assert out == {"Parking": "موقف سيارات"}
    assert cache.values["bm:topic-ar:parking"] == "موقف سيارات"


async def test_cached_label_never_calls_the_model(db, cache, monkeypatch):
    cache.values["bm:topic-ar:parking"] = "موقف سيارات"

    import app.modules.llm.gateway as gateway

    async def explode(*_a, **_k):
        raise AssertionError("LLM must not be called for cached labels")

    monkeypatch.setattr(gateway, "resolve_tenant_model", explode)
    monkeypatch.setattr(gateway, "complete", explode)

    out = await topics.translate_topic_keywords_with_llm(db, "tenant-1", ["Parking"])
    assert out == {"Parking": "موقف سيارات"}


async def test_failure_is_negative_cached_and_skipped(db, cache, monkeypatch):
    cache.values["bm:topic-ar:fail:parking"] = "1"

    import app.modules.llm.gateway as gateway

    async def explode(*_a, **_k):
        raise AssertionError("a backed-off keyword must not be retried")

    monkeypatch.setattr(gateway, "resolve_tenant_model", explode)
    monkeypatch.setattr(gateway, "complete", explode)

    assert await topics.translate_topic_keywords_with_llm(db, "tenant-1", ["Parking"]) == {}


async def test_llm_failure_writes_backoff_marker(db, cache, monkeypatch):
    import app.modules.llm.gateway as gateway

    async def fake_model(_db):
        return object()

    async def boom(**_kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(gateway, "resolve_tenant_model", fake_model)
    monkeypatch.setattr(gateway, "complete", boom)

    assert await topics.translate_topic_keywords_with_llm(db, "tenant-1", ["Parking"]) == {}
    assert cache.values["bm:topic-ar:fail:parking"] == "1"


async def test_warmer_groups_by_tenant_and_caps(db, monkeypatch):
    tenant_a = f"tenant-a-{uuid.uuid4()}"
    tenant_b = f"tenant-b-{uuid.uuid4()}"
    for tenant, keyword in (
        (tenant_a, "Parking"),
        (tenant_a, "Queue"),
        (tenant_b, "Coffee"),
    ):
        db.add(
            FocusedKeyword(
                id=str(uuid.uuid4()),
                tenant_id=tenant,
                keyword=keyword,
                keyword_key=keyword.lower(),
            )
        )
    await db.commit()

    calls: list[tuple[str, list[str]]] = []

    async def fake_translate(_db, tenant_id, keywords):
        calls.append((tenant_id, list(keywords)))
        return {kw: "عربي" for kw in keywords}

    monkeypatch.setattr(topics, "translate_topic_keywords_with_llm", fake_translate)

    result = await topics.warm_topic_arabic_labels(db, limit_keywords=10)

    by_tenant = dict(calls)
    assert by_tenant[tenant_a] == ["Parking", "Queue"]
    assert by_tenant[tenant_b] == ["Coffee"]
    assert result["translated"] == 3
    assert result["tenants"] >= 2


async def test_warmer_respects_keyword_budget(db, monkeypatch):
    tenant = f"tenant-{uuid.uuid4()}"
    for keyword in ("Parking", "Queue", "Coffee"):
        db.add(
            FocusedKeyword(
                id=str(uuid.uuid4()),
                tenant_id=tenant,
                keyword=keyword,
                keyword_key=keyword.lower(),
            )
        )
    await db.commit()

    seen: list[str] = []

    async def fake_translate(_db, _tenant_id, keywords):
        seen.extend(keywords)
        return {}

    monkeypatch.setattr(topics, "translate_topic_keywords_with_llm", fake_translate)

    await topics.warm_topic_arabic_labels(db, limit_keywords=2)
    assert len(seen) <= 2
