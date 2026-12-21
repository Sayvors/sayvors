"""Embedding providers and the admin-managed embedding configuration.

The embedding backend is configured **apart** from the text-generation
providers: an admin picks the provider, the model and (optionally) its own
API key. That matters because the two are bought and rotated separately, and
because with pgvector the embedding model is load-bearing — vectors from
different models are not comparable, so the configured model decides which
stored chunks the vector search may score.

Without an active embedding configuration the code falls back to the
text-generation keys (Gemini → local Ollama → OpenAI), so an installation
that has not configured embeddings on purpose keeps working. The fallback is
logged, never silent.
"""
import hashlib
import logging
import time
from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from typing import Any

import httpx

logger = logging.getLogger(__name__)

EMBED_CACHE_TTL = 86400 * 30

# Every provider is normalised to the same width. A pgvector column holds one
# dimension, and the previous mixed widths (1024 here, 768 for Gemini) is
# exactly what made the old JSON column skip chunks instead of searching
# them.
CANONICAL_DIMENSIONS = 1024

# The embedding backends this codebase knows how to call.
#
# Model names are deliberately absent. Providers add, rename and retire models
# on their own schedule, so the only authoritative list is the provider's own
# API: the admin fetches it live (see list_available_models) and the choice is
# stored in the database. A built-in default would silently route tenants to a
# model the admin never picked — which is how vectors end up from two
# different models and stop being comparable.
EMBEDDING_PROVIDERS: tuple[str, ...] = (
    "gemini",
    "openai",
    "ollama",
    "openrouter",
    "nvidia",
)

# How long a built provider is reused before the configuration is re-read.
# Mirrors the LLM provider overlay: an admin save reaches one worker
# immediately, the others pick it up within the TTL.
PROVIDER_CACHE_SECONDS = 15.0

# Overridable in tests (defaults to the production session factory).
_session_factory = None

_provider: "EmbeddingProvider | None" = None
_provider_signature: str = ""
_provider_loaded_at: float = 0.0


class EmbeddingProvider(ABC):
    # Provider family used as the pricing rate-card key and usage-event
    # provider (never the Python class name). Subclasses override.
    provider = "unknown"

    @abstractmethod
    async def embed(self, texts: list[str], input_type: str = "query") -> list[list[float]]:
        ...

    async def embed_with_usage(
        self, texts: list[str], input_type: str = "query"
    ) -> tuple[list[list[float]], int | None]:
        """Return vectors and the provider-reported token count when available.

        Providers that return usage override this; the default estimates
        nothing here and lets the metering layer record an approximate batch.
        """
        return await self.embed(texts, input_type=input_type), None

    @abstractmethod
    def dimensions(self) -> int:
        ...

    @property
    def model_tag(self) -> str:
        """Identity of the model that produced a vector.

        Vectors from different models are not comparable, so a chunk is only
        vector-searchable against a query built with the same model. The tag
        is stored on the chunk row and used as a filter.
        """
        return f"{self.__class__.__name__}:{self.model}"


class OllamaEmbeddingProvider(EmbeddingProvider):
    provider = "ollama"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ):
        self.model = model or ""
        self._dims = CANONICAL_DIMENSIONS
        self.base_url = (base_url or "http://localhost:11434").rstrip("/")
        # Ollama needs no key; a configured one is accepted and ignored.
        self._api_key = api_key

    def dimensions(self) -> int:
        return self._dims

    async def embed(self, texts: list[str], input_type: str = "query") -> list[list[float]]:
        vectors, _ = await self.embed_with_usage(texts, input_type=input_type)
        return vectors

    async def embed_with_usage(
        self, texts: list[str], input_type: str = "query"
    ) -> tuple[list[list[float]], int | None]:
        batch_size = 32
        all_embeddings: list[list[float]] = []
        total_tokens = 0
        saw_usage = False

        async with httpx.AsyncClient(timeout=120) as client:
            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                resp = await client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.model, "input": batch},
                )
                resp.raise_for_status()
                data = resp.json()
                all_embeddings.extend(data["embeddings"])
                count = data.get("prompt_eval_count")
                if isinstance(count, int) and count >= 0:
                    total_tokens += count
                    saw_usage = True

        return all_embeddings, total_tokens if saw_usage else None


class OpenAIEmbeddingProvider(EmbeddingProvider):
    provider = "openai"

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.model = model or ""
        self._dims = CANONICAL_DIMENSIONS
        self._api_key = api_key

    def dimensions(self) -> int:
        return self._dims

    async def embed(self, texts: list[str], input_type: str = "query") -> list[list[float]]:
        vectors, _ = await self.embed_with_usage(texts, input_type=input_type)
        return vectors

    async def embed_with_usage(
        self, texts: list[str], input_type: str = "query"
    ) -> tuple[list[list[float]], int | None]:
        from openai import AsyncOpenAI

        from ..llm.providers.registry import resolve_provider_key

        api_key = self._api_key or (resolve_provider_key("openai")[0] or "")
        if not api_key:
            raise RuntimeError(
                "No OpenAI embedding key configured. Add one under "
                "Admin → Embeddings, or in Admin → LLMs."
            )
        # The async context manager closes the underlying httpx client; a
        # per-call client that is never closed leaks sockets and makes the
        # SDK's __del__ raise AttributeError at GC time.
        async with AsyncOpenAI(api_key=api_key) as client:
            batch_size = 2048
            all_embeddings: list[list[float]] = []
            total_tokens = 0
            saw_usage = False

            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                resp = await client.embeddings.create(
                    model=self.model,
                    input=batch,
                    dimensions=self._dims,
                )
                all_embeddings.extend([e.embedding for e in resp.data])
                usage = getattr(resp, "usage", None)
                if usage is not None:
                    count = getattr(usage, "prompt_tokens", None)
                    if count is None:
                        count = getattr(usage, "total_tokens", None)
                    if count is not None:
                        total_tokens += int(count or 0)
                        saw_usage = True

        return all_embeddings, total_tokens if saw_usage else None


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Gemini embeddings (gemini-embedding-001, truncated to the canonical width)."""

    provider = "gemini"

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.model = model or ""
        self._dims = CANONICAL_DIMENSIONS
        self._api_key = api_key

    def dimensions(self) -> int:
        return self._dims

    async def embed(self, texts: list[str], input_type: str = "query") -> list[list[float]]:
        vectors, _ = await self.embed_with_usage(texts, input_type=input_type)
        return vectors

    async def embed_with_usage(
        self, texts: list[str], input_type: str = "query"
    ) -> tuple[list[list[float]], int | None]:
        from google import genai

        from ..llm.providers.registry import resolve_provider_key

        api_key = self._api_key or (resolve_provider_key("gemini")[0] or "")
        if not api_key:
            raise RuntimeError(
                "No Gemini embedding key configured. Add one under "
                "Admin → Embeddings, or in Admin → LLMs."
            )
        # Async context manager closes the httpx client even when the
        # request fails; otherwise every embed call leaks a connection pool.
        async with genai.Client(api_key=api_key).aio as client:
            batch_size = 100
            all_embeddings: list[list[float]] = []
            total_tokens = 0
            saw_usage = False
            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                resp = await client.models.embed_content(
                    model=self.model,
                    contents=batch,
                    config={"output_dimensionality": self._dims},
                )
                all_embeddings.extend([list(e.values) for e in resp.embeddings])
                usage_meta = getattr(resp, "usage_metadata", None)
                if usage_meta is not None:
                    count = getattr(usage_meta, "prompt_token_count", None)
                    if count is None:
                        count = getattr(usage_meta, "total_token_count", None)
                    if count is not None:
                        total_tokens += int(count or 0)
                        saw_usage = True
        return all_embeddings, total_tokens if saw_usage else None


class OpenAICompatibleEmbeddingProvider(EmbeddingProvider):
    """OpenAI-compatible embedding provider (OpenRouter, NVIDIA Build, etc.).

    Reuses the OpenAI SDK with a custom base URL. The API key is resolved
    from the admin config or the LLM provider registry.
    """

    provider = "openai"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        default_model: str = "",
        default_base_url: str = "",
    ):
        self.model = model or default_model
        self._dims = CANONICAL_DIMENSIONS
        self._api_key = api_key
        self._base_url = base_url or default_base_url

    def dimensions(self) -> int:
        return self._dims

    async def embed(self, texts: list[str], input_type: str = "query") -> list[list[float]]:
        vectors, _ = await self.embed_with_usage(texts, input_type=input_type)
        return vectors

    async def embed_with_usage(
        self, texts: list[str], input_type: str = "query"
    ) -> tuple[list[list[float]], int | None]:
        from openai import AsyncOpenAI

        from ..llm.providers.registry import resolve_provider_key

        api_key = self._api_key
        if not api_key:
            # Try to resolve from LLM registry
            for provider_name in ("openrouter", "nvidia", "openai"):
                try:
                    key, _ = resolve_provider_key(provider_name)
                    if key:
                        api_key = key
                        break
                except Exception:
                    pass
        if not api_key:
            raise RuntimeError(
                "No API key configured. Add one under Admin → Embeddings."
            )

        # One client per call, closed on exit: a shared client cannot be
        # reused safely across event loops (tests, worker threads).
        async with AsyncOpenAI(api_key=api_key, base_url=self._base_url) as client:
            batch_size = 2048
            all_embeddings: list[list[float]] = []
            total_tokens = 0
            saw_usage = False
            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                kwargs: dict = {"model": self.model, "input": batch}
                # NVIDIA asymmetric models require input_type
                if "nvidia" in (self._base_url or ""):
                    kwargs["extra_body"] = {"input_type": input_type}
                try:
                    resp = await client.embeddings.create(**kwargs, dimensions=self._dims)
                except Exception:
                    # Some models reject `dimensions`; retry without it and
                    # let canonical_vector drop non-canonical widths.
                    resp = await client.embeddings.create(**kwargs)
                all_embeddings.extend([e.embedding for e in resp.data])
                usage = getattr(resp, "usage", None)
                if usage is not None:
                    count = getattr(usage, "prompt_tokens", None)
                    if count is None:
                        count = getattr(usage, "total_tokens", None)
                    if count is not None:
                        total_tokens += int(count or 0)
                        saw_usage = True
        return all_embeddings, total_tokens if saw_usage else None


class OpenRouterEmbeddingProvider(OpenAICompatibleEmbeddingProvider):
    """OpenRouter embeddings (OpenAI-compatible)."""

    provider = "openrouter"

    def __init__(self, api_key: str | None = None, model: str | None = None, base_url: str | None = None):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url,
            default_model="",
            default_base_url="https://openrouter.ai/api/v1",
        )


class NvidiaEmbeddingProvider(OpenAICompatibleEmbeddingProvider):
    """NVIDIA Build embeddings (OpenAI-compatible, free tier available)."""

    provider = "nvidia"

    def __init__(self, api_key: str | None = None, model: str | None = None, base_url: str | None = None):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url,
            default_model="",
            default_base_url="https://integrate.api.nvidia.com/v1",
        )


# ── Configuration (admin-managed) ─────────────────────────────────────


@asynccontextmanager
async def _session():
    """A database session for the configuration reads.

    The caller may pass its own session (the admin endpoints do); this is
    the fallback for the search path, which has no session of its own.
    """
    if _session_factory is not None:
        async with _session_factory() as session:
            yield session
        return
    from ...database import async_session

    async with async_session() as session:
        yield session


def _decrypt(encrypted: str | None) -> str | None:
    if not encrypted:
        return None
    try:
        from ..channels.service import decrypt_token

        return decrypt_token(encrypted)
    except Exception:
        logger.warning("Embedding provider key could not be decrypted")
        return None


def _row_to_config(row) -> dict[str, Any]:
    """Public shape of a configuration row (never carries the key)."""
    return {
        "provider": row.provider,
        "model": row.model,
        "has_key": bool(row.key_encrypted),
        "enabled": bool(row.enabled),
        "active": bool(row.active),
        "base_url": row.base_url,
    }


def _row_to_internal(row) -> dict[str, Any]:
    return {**_row_to_config(row), "key": _decrypt(row.key_encrypted)}


async def _read_configs(db) -> list[dict[str, Any]]:
    from sqlalchemy import select

    from .models import EmbeddingProviderConfig

    rows = (await db.execute(select(EmbeddingProviderConfig))).scalars().all()
    return [_row_to_config(row) for row in rows]


async def _read_active(db) -> dict[str, Any] | None:
    from sqlalchemy import select

    from .models import EmbeddingProviderConfig

    row = (
        (
            await db.execute(
                select(EmbeddingProviderConfig).where(
                    EmbeddingProviderConfig.active.is_(True)
                )
            )
        )
        .scalars()
        .first()
    )
    return _row_to_internal(row) if row is not None else None


async def _read_one(db, provider: str) -> dict[str, Any] | None:
    from sqlalchemy import select

    from .models import EmbeddingProviderConfig

    row = (
        (
            await db.execute(
                select(EmbeddingProviderConfig).where(
                    EmbeddingProviderConfig.provider == provider
                )
            )
        )
        .scalars()
        .first()
    )
    return _row_to_internal(row) if row is not None else None


async def list_embedding_configs(db=None) -> list[dict[str, Any]]:
    """Every configured embedding provider (admin view, no key material)."""
    if db is not None:
        return await _read_configs(db)
    async with _session() as session:
        return await _read_configs(session)


async def get_active_embedding_config(db=None) -> dict[str, Any] | None:
    """The active embedding provider (with its decrypted key), or None."""
    if db is not None:
        return await _read_active(db)
    async with _session() as session:
        return await _read_active(session)


async def get_embedding_config(provider: str, db=None) -> dict[str, Any] | None:
    """One provider's configuration, including its decrypted key.

    The model-list endpoint uses this so a refresh works with the key already
    stored, instead of forcing the admin to paste it again just to browse.
    """
    if db is not None:
        return await _read_one(db, provider)
    async with _session() as session:
        return await _read_one(session, provider)


async def save_embedding_config(
    provider: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    enabled: bool | None = None,
    activate: bool = False,
    db=None,
) -> dict[str, Any]:
    """Store an embedding provider configuration.

    ``api_key`` of None keeps the stored key, an empty string clears it.
    """
    KNOWN_PROVIDERS = set(EMBEDDING_PROVIDERS)
    if provider not in KNOWN_PROVIDERS:
        raise ValueError(f"Unknown embedding provider: {provider}. Known: {', '.join(sorted(KNOWN_PROVIDERS))}")
    # Model is free-form: the admin picks from a live list fetched from the
    # provider's API, so we no longer hardcode or validate model names.

    from sqlalchemy import select

    from .models import EmbeddingProviderConfig

    async def _save(session) -> dict[str, Any]:
        row = (
            (
                await session.execute(
                    select(EmbeddingProviderConfig).where(
                        EmbeddingProviderConfig.provider == provider
                    )
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            row = EmbeddingProviderConfig(provider=provider, enabled=True, active=False)
            session.add(row)
        if model is not None:
            row.model = model
        if api_key is not None:
            if api_key:
                from ..channels.service import encrypt_token

                row.key_encrypted = encrypt_token(api_key)
            else:
                row.key_encrypted = None
        if base_url is not None:
            row.base_url = base_url or None
        if enabled is not None:
            row.enabled = enabled
        if activate:
            # Exactly one active provider: vectors from two models cannot be
            # compared, so a half-switched state would silently drop results.
            for other in (
                (await session.execute(select(EmbeddingProviderConfig)))
                .scalars()
                .all()
            ):
                if other.provider != provider:
                    other.active = False
            row.active = True
        await session.commit()
        return _row_to_config(row)

    if db is not None:
        result = await _save(db)
    else:
        async with _session() as session:
            result = await _save(session)
    reset_embedding_provider()
    return result


async def corpus_stats(db=None) -> dict[str, int]:
    """How many chunks exist and how many of them carry a vector."""
    from sqlalchemy import func, select

    from .models import DocumentChunk

    async def _stats(session) -> dict[str, int]:
        total = int(
            (
                await session.execute(
                    select(func.count()).select_from(DocumentChunk)
                )
            ).scalar_one()
            or 0
        )
        with_vector = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(DocumentChunk)
                    .where(DocumentChunk.embedding_vector.is_not(None))
                )
            ).scalar_one()
            or 0
        )
        return {"chunks_total": total, "chunks_with_vector": with_vector}

    if db is not None:
        return await _stats(db)
    async with _session() as session:
        return await _stats(session)


# ── Provider selection ────────────────────────────────────────────────


def _config_signature(config: dict[str, Any] | None) -> str:
    if not config:
        return "fallback"
    key = config.get("key") or ""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12] if key else "none"
    return (
        f"{config.get('provider')}:{config.get('model')}:{digest}:{config.get('base_url')}"
    )


def _configured_model(config: dict[str, Any]) -> str:
    """The model the admin saved for this provider.

    There is no built-in default: only the provider knows which model names
    exist today, and guessing one turns a configuration mistake into an
    opaque provider error on the first embed call.
    """
    model = (config.get("model") or "").strip()
    if not model:
        raise RuntimeError(
            f"No embedding model configured for {config.get('provider')}. "
            "Pick one under Admin → Embeddings."
        )
    return model


async def _build_provider(config: dict[str, Any] | None) -> EmbeddingProvider:
    """Build the provider for a configuration row.

    Fails closed when nothing is configured: keyword-only search is better
    than silently embedding queries with a model nobody selected.
    """
    if not config:
        raise RuntimeError(
            "No embedding provider is configured. Pick a provider and a model "
            "under Admin → Embeddings."
        )

    provider = config["provider"]
    model = _configured_model(config)
    key = config.get("key")
    base_url = config.get("base_url")
    if provider == "gemini":
        return GeminiEmbeddingProvider(api_key=key, model=model)
    if provider == "openai":
        return OpenAIEmbeddingProvider(api_key=key, model=model)
    if provider == "ollama":
        return OllamaEmbeddingProvider(api_key=key, base_url=base_url, model=model)
    if provider == "openrouter":
        return OpenRouterEmbeddingProvider(api_key=key, base_url=base_url, model=model)
    if provider == "nvidia":
        return NvidiaEmbeddingProvider(api_key=key, base_url=base_url, model=model)
    raise ValueError(f"Unknown embedding provider: {provider}")


async def get_embedding_provider() -> EmbeddingProvider:
    """The provider the search path uses.

    Reads the active embedding configuration (cached for a few seconds) and
    builds the matching provider. A configured provider without its own key
    falls back to the text-generation key of the same provider, so an
    operator can start with a model only and add the dedicated key later.
    """
    global _provider, _provider_signature, _provider_loaded_at

    now = time.monotonic()
    if (
        _provider is not None
        and (now - _provider_loaded_at) < PROVIDER_CACHE_SECONDS
    ):
        return _provider

    config = await get_active_embedding_config()
    if (
        config
        and not config.get("key")
        and config.get("provider") != "ollama"
    ):
        from ..llm.providers.registry import resolve_provider_key

        chat_key, _ = resolve_provider_key(config["provider"])
        if chat_key:
            logger.warning(
                "Embedding provider %s has no dedicated key; using the "
                "text-generation key of the same provider.",
                config["provider"],
            )
            config = {**config, "key": chat_key}

    signature = _config_signature(config)
    if _provider is None or signature != _provider_signature:
        _provider = await _build_provider(config)
        _provider_signature = signature
    _provider_loaded_at = now
    return _provider


async def embed_texts_with_usage(
    provider: EmbeddingProvider,
    texts: list[str],
    *,
    input_type: str = "query",
) -> tuple[list[list[float]], int | None]:
    """Call a provider and carry its reported tokens without shared state."""
    method = getattr(provider, "embed_with_usage", None)
    if callable(method):
        return await method(texts, input_type=input_type)
    return await provider.embed(texts, input_type=input_type), None


def _estimate_embedding_tokens(texts: list[str]) -> int:
    """Conservative fallback when a provider returns no usage metadata."""
    return max(1, sum((len(t or "") + 3) // 4 for t in texts))


def _embedding_identity(provider) -> tuple[str, str, str]:
    """(provider family, model name, model_id) for one embedding provider.

    Model ids use the provider family (``openai:text-embedding-3-small``) so
    pricing resolves the embedding rate card and usage rows group by family.
    """
    provider_name = str(
        getattr(provider, "provider", None)
        or getattr(provider, "name", lambda: "")()
        or "embedding"
    )
    model_name = str(getattr(provider, "model", None) or "")
    model_tag = str(getattr(provider, "model_tag", None) or "")
    if provider_name in ("unknown", "embedding") and ":" in model_tag:
        provider_name = model_tag.split(":", 1)[0]
    if not model_name and ":" in model_tag:
        model_name = model_tag.split(":", 1)[1]
    model_id = f"{provider_name}:{model_name}" if model_name else model_tag
    return provider_name, model_name or model_tag, model_id


async def record_embedding_usage(
    tenant_id: str | None,
    provider,
    texts: list[str],
    vectors: list,
    token_usage: int | None = None,
    *,
    status: str = "ok",
    error: str | None = None,
    cost_cents: int = 0,
    cost_micro_usd: int | None = None,
    ledger_id: str | None = None,
    existing_id: str | None = None,
) -> bool:
    """Persist one embedding batch under ``rag.embed``.

    Uses the provider-reported token count when available (OpenAI, compatible
    APIs, Gemini, Ollama); otherwise falls back to a ~4-chars/token estimate.
    Pricing uses the embedding-specific rate card (``embed_input``), and the
    event carries the same cost/ledger fields as an LLM call so finance rows
    include embedding spend.
    """
    from types import SimpleNamespace

    from ..billing import pricing
    from ..billing.units import micro_to_cents_ceil
    from ..llm.usage import await_maybe, record_usage_event

    provider_name, model_name, model_id = _embedding_identity(provider)
    if status == "ok" and not vectors:
        status = "error"
        error = error or "embedding provider returned no vectors"
    reported = (
        int(token_usage)
        if token_usage is not None and int(token_usage) > 0
        else None
    )
    tokens = reported if reported is not None else _estimate_embedding_tokens(texts)
    req = SimpleNamespace(
        tenant_id=tenant_id,
        model_id=model_id or None,
        model=model_name,
        purpose="rag.embed",
        channel_id=None,
    )
    resp = SimpleNamespace(
        provider=provider_name,
        usage=SimpleNamespace(
            prompt_tokens=tokens,
            completion_tokens=0,
            total_tokens=tokens,
        ),
    )
    legacy_cost_cents = (
        max(0, int(cost_cents))
        if cost_cents
        else (
            micro_to_cents_ceil(max(0, int(cost_micro_usd)))
            if cost_micro_usd is not None and cost_micro_usd > 0
            else 0
        )
    )
    return await await_maybe(record_usage_event(
        req,
        resp,
        0,
        status=status,
        error=error,
        cost_cents=legacy_cost_cents,
        cost_micro_usd=cost_micro_usd,
        ledger_id=ledger_id,
        pricing_kind=pricing.EMBED_INPUT,
        existing_id=existing_id,
    ))


async def metered_embed_texts(
    provider: EmbeddingProvider,
    texts: list[str],
    *,
    input_type: str = "query",
    tenant_id: str | None = None,
    purpose: str = "rag.embed",
) -> tuple[list[list[float]], int | None]:
    """Embed texts with a budget hold, exact settle and durable usage row.

    The pre-flight hold uses the conservative character estimate so an empty
    wallet blocks the provider call (the caller degrades to keyword search or
    stores documents without vectors). After the provider responds, the hold
    settles to the reported token cost. Budget errors propagate so callers can
    mark the result degraded; provider failures refund the hold and record a
    zero-cost error event before re-raising.
    """
    from ..billing import pricing
    from ..llm.usage import await_maybe, start_usage_event

    provider_name, model_name, model_id = _embedding_identity(provider)
    estimated_tokens = _estimate_embedding_tokens(texts)
    reservation = None
    if tenant_id:
        from ..billing.budget import reserve, settle

        await pricing.ensure_fresh()
        hold_micro = pricing.embedding_charge_micro_usd(model_id, estimated_tokens)
        if hold_micro > 0:
            reservation = await reserve(
                tenant_id,
                0,
                amount_micro_usd=hold_micro,
                model_id=model_id or None,
                purpose=purpose,
            )
    start = await start_usage_event(
        tenant_id=tenant_id,
        provider=provider_name,
        model_id=model_id or None,
        api_model=model_name,
        purpose="rag.embed",
        ledger_id=reservation.id if reservation is not None else None,
    )

    try:
        vectors, token_usage = await embed_texts_with_usage(
            provider, texts, input_type=input_type
        )
    except Exception as e:  # noqa: BLE001 - refund then surface to caller
        if reservation is not None:
            from ..billing.budget import settle

            await settle(
                reservation, 0, actual_micro_usd=0, tenant_id=tenant_id,
                prompt_tokens=0, completion_tokens=0,
            )
        await await_maybe(record_embedding_usage(
            tenant_id, provider, texts, [], None,
            status="error", error=str(e)[:300], cost_micro_usd=0,
            ledger_id=reservation.id if reservation is not None else None,
            existing_id=start.event_id,
        ))
        raise

    actual_tokens = (
        int(token_usage)
        if token_usage is not None and int(token_usage) > 0
        else estimated_tokens
    )
    actual_micro = (
        pricing.embedding_charge_micro_usd(model_id, actual_tokens)
        if vectors else 0
    )
    if reservation is not None:
        from ..billing.budget import settle

        await settle(
            reservation,
            0,
            actual_micro_usd=actual_micro,
            tenant_id=tenant_id,
            prompt_tokens=actual_tokens,
            completion_tokens=0,
        )
    await await_maybe(record_embedding_usage(
        tenant_id,
        provider,
        texts,
        vectors,
        token_usage,
        status="ok" if vectors else "error",
        cost_micro_usd=actual_micro,
        ledger_id=reservation.id if reservation is not None else None,
        existing_id=start.event_id,
    ))
    return vectors, token_usage


async def embed_query(
    text: str, *, tenant_id: str | None = None
) -> tuple[list[float] | None, str | None]:
    """Embed one retrieval query, reusing the shared Redis cache.

    Every customer message re-embedding "price?" or "hours?" is pure waste at
    scale. The cache is shared across tenants — an embedding of identical text
    is identical for everyone — and keyed by model tag, so an admin switching
    providers cannot silently pair a stale vector with new-model chunks.
    Returns ``(vector, model_tag)``; on provider/budget failure the caller
    degrades to keyword search exactly as before.
    """
    from .cache import (
        get_cached_embedding,
        note_embed_cache_result,
        set_cached_embedding,
    )

    provider = await get_embedding_provider()
    model = provider.model_tag
    cached = await get_cached_embedding(text, model=model)
    if cached is not None:
        await note_embed_cache_result(hit=True)
        return cached, model

    vectors, _token_usage = await metered_embed_texts(
        provider, [text], input_type="query", tenant_id=tenant_id
    )
    vector = vectors[0] if vectors else None
    await note_embed_cache_result(hit=False)
    if vector is not None:
        await set_cached_embedding(text, vector, model=model)
    return vector, model


async def list_available_models(provider: str, api_key: str | None = None, base_url: str | None = None) -> list[str]:
    """Fetch the live model list from a provider's API.

    Model names are never hardcoded: providers add and retire models on their
    own schedule, so the admin picks from whatever the provider offers right
    now. Raises RuntimeError with a diagnosable message when the provider is
    unreachable or rejects the key — an empty dropdown must never look like
    "this provider has no models".
    """
    import httpx

    if provider not in EMBEDDING_PROVIDERS:
        raise ValueError(f"Unknown embedding provider: {provider}")

    if provider == "ollama":
        url = (base_url or "http://localhost:11434").rstrip("/") + "/api/tags"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            raise RuntimeError(f"Ollama model list unavailable at {url}: {exc}") from exc
        return sorted(
            {m["name"] for m in data.get("models", []) if m.get("name")}
        )

    if provider in ("openai", "openrouter", "nvidia"):
        url_map = {
            "openai": "https://api.openai.com/v1",
            "openrouter": "https://openrouter.ai/api/v1",
            "nvidia": "https://integrate.api.nvidia.com/v1",
        }
        base = (base_url or url_map[provider]).rstrip("/")
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(f"{base}/models", headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            raise RuntimeError(
                f"{provider} model list unavailable at {base}: {exc}"
            ) from exc
        return sorted(
            {m["id"] for m in data.get("data", []) if m.get("id")}
        )

    if provider == "gemini":
        from google import genai

        key = api_key
        if not key:
            from ..llm.providers.registry import resolve_provider_key

            key = resolve_provider_key("gemini")[0]
        if not key:
            raise RuntimeError(
                "No Gemini API key configured. Add one under Admin → Embeddings."
            )
        try:
            async with genai.Client(api_key=key).aio as client:
                names = [
                    model.name
                    async for model in await client.models.list()
                    if model.name and "embedContent" in (model.supported_actions or [])
                ]
        except Exception as exc:
            raise RuntimeError(f"Gemini model list unavailable: {exc}") from exc
        # Gemini returns "models/<id>"; the bare id is what the admin
        # recognises and what embed_content accepts too.
        return sorted({name.removeprefix("models/") for name in names})

    raise ValueError(f"Unknown embedding provider: {provider}")



async def test_embedding_provider(
    provider: str | None = None, db=None
) -> dict[str, Any]:
    """Embed a sample string and report what came back."""
    started = time.perf_counter()

    async def _run(session) -> dict[str, Any]:
        if provider:
            if provider not in EMBEDDING_PROVIDERS:
                raise ValueError(f"Unknown embedding provider: {provider}")
            config = await _read_one(session, provider)
            if config is None:
                # No row yet: let _build_provider fail closed with the
                # "pick a model" message instead of inventing one here.
                config = {
                    "provider": provider,
                    "model": None,
                    "has_key": False,
                    "enabled": True,
                    "active": False,
                    "base_url": None,
                    "key": None,
                }
        else:
            config = await _read_active(session)

        try:
            embedding_provider = await _build_provider(config)
            vectors = await embedding_provider.embed(
                ["Sayvors embedding health check"]
            )
            dimensions = len(vectors[0]) if vectors else 0
            latency_ms = int((time.perf_counter() - started) * 1000)
            ok = dimensions == CANONICAL_DIMENSIONS
            return {
                "ok": ok,
                "provider": (config or {}).get("provider"),
                "model": embedding_provider.model,
                "dimensions": dimensions,
                "latency_ms": latency_ms,
                "detail": (
                    "Embedding API answered with the canonical width."
                    if ok
                    else f"Expected {CANONICAL_DIMENSIONS} dimensions, "
                    f"got {dimensions}."
                ),
            }
        except Exception as e:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "provider": (config or {}).get("provider"),
                "model": (config or {}).get("model"),
                "dimensions": 0,
                "latency_ms": latency_ms,
                "detail": str(e)[:300],
            }

    if db is not None:
        return await _run(db)
    async with _session() as session:
        return await _run(session)


def reset_embedding_provider() -> None:
    """Forget the cached provider (tests / key rotation)."""
    global _provider, _provider_signature, _provider_loaded_at
    _provider = None
    _provider_signature = ""
    _provider_loaded_at = 0.0


def canonical_vector(values: list[float] | None) -> list[float] | None:
    """Return the vector only when it has the canonical width.

    A provider that answers with a different width would produce vectors the
    pgvector column cannot hold. Dropping them keeps the corpus consistent:
    the chunk stays searchable by keyword instead of failing the write.
    """
    if not values:
        return None
    if len(values) != CANONICAL_DIMENSIONS:
        logger.warning(
            "Embedding width %s is not the canonical %s; storing the chunk "
            "without a vector",
            len(values),
            CANONICAL_DIMENSIONS,
        )
        return None
    return [float(value) for value in values]
