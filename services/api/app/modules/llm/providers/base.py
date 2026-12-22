import asyncio
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator


DEFAULT_LLM_REQUEST_TIMEOUT_SECONDS = 60.0


class ProviderError(Exception):
    def __init__(self, provider: str, message: str, status_code: int = 502):
        self.provider = provider
        self.message = message
        self.status_code = status_code
        super().__init__(f"{provider}: {message}")


def resolve_llm_timeout(timeout_seconds: float | None = None) -> float:
    """Resolve the hard timeout for one provider call.

    An explicit per-request budget (the AI-reply deadline) wins; otherwise the
    process setting applies. Missing, non-finite, or non-positive values fall
    back to the default so a bad env var can never disable the guard.
    """
    raw = timeout_seconds
    if raw is None:
        from ....config import settings

        raw = getattr(
            settings,
            "LLM_REQUEST_TIMEOUT_SECONDS",
            DEFAULT_LLM_REQUEST_TIMEOUT_SECONDS,
        )
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_LLM_REQUEST_TIMEOUT_SECONDS
    if not math.isfinite(value) or value <= 0:
        return DEFAULT_LLM_REQUEST_TIMEOUT_SECONDS
    return value


@dataclass
class LLMMessage:
    role: str
    content: str


def merge_consecutive(messages: list[LLMMessage]) -> list[LLMMessage]:
    """Fold back-to-back same-role messages into one.

    Real chat histories are not strictly alternating: a customer often sends
    "Hi", "Bro what the hell", "Hi" before any reply lands. Some chat
    templates choke on that — qwen3 on Groq silently returns a 1-token EMPTY
    completion (finish=stop) for two consecutive user turns, which looked
    like "the AI stopped replying". Merging is lossless for the model and
    keeps every provider happy.
    """
    merged: list[LLMMessage] = []
    for m in messages:
        if merged and merged[-1].role == m.role:
            merged[-1].content = f"{merged[-1].content}\n{m.content}"
        else:
            merged.append(LLMMessage(role=m.role, content=m.content))
    return merged


@dataclass
class ToolParameter:
    """One JSON-schema property of a tool's input object."""

    type: str  # "string" | "integer" | "number" | "boolean" | "array"
    description: str = ""
    enum: list[str] | None = None
    items_type: str | None = None  # for type == "array"


@dataclass
class ToolDefinition:
    """Provider-agnostic function-calling tool."""

    name: str
    description: str
    parameters: dict[str, ToolParameter] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)


@dataclass
class ToolCall:
    name: str
    arguments: dict
    call_id: str = ""


@dataclass
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LLMRequest:
    model: str  # provider-specific model name e.g. "gpt-4o"
    messages: list[LLMMessage] = field(default_factory=list)
    system_prompt: str | None = None
    temperature: float = 0.7
    max_tokens: int = 1000
    stream: bool = False
    tools: list[ToolDefinition] = field(default_factory=list)
    # Inline images for multimodal calls: (mime_type, bytes), attached to the
    # last user message. Providers without vision support ignore these.
    images: list[tuple[str, bytes]] = field(default_factory=list)
    # Metering context (optional — recorded per call, never affects generation).
    tenant_id: str | None = None
    model_id: str | None = None  # catalog id e.g. "groq:oss-120b"
    purpose: str | None = None  # e.g. "review_engine.generate"
    channel_id: str | None = None
    # Set by a streaming provider's final usage chunk on THIS request object.
    # Never stored on the provider: provider instances are shared across
    # concurrent tenants, so provider-level state can mix token counts.
    stream_usage: LLMUsage | None = field(default=None, repr=False)
    # Optional per-call ceiling (seconds) overriding the process-wide LLM
    # timeout. Used by the AI-reply deadline so two sequential calls share one
    # budget instead of each getting the full timeout.
    timeout_seconds: float | None = None


@dataclass
class LLMResponse:
    content: str
    provider: str
    model: str  # actual model name returned by provider
    usage: LLMUsage = field(default_factory=LLMUsage)
    finish_reason: str = "stop"
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMProvider(ABC):
    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Timed template: runs _complete, records metering, re-raises errors.

        A tenant request takes a durable micro-USD hold BEFORE the provider is
        called (402 when the wallet is empty, 503 when the ledger is
        unavailable). A pending usage row is pre-written before the provider
        call and finalized afterwards (crash-safe), and the hold is settled
        exactly once to the exact micro-USD cost. Metering never breaks
        generation.
        """
        import time

        reservation = None
        if req.tenant_id:
            from ...billing.budget import BudgetExhausted, BudgetUnavailable, reserve

            try:
                reservation = await reserve(
                    req.tenant_id,
                    model_id=req.model_id,
                    purpose=req.purpose,
                )
            except (BudgetExhausted, BudgetUnavailable) as e:
                from ..usage import await_maybe, record_usage_event

                await await_maybe(record_usage_event(
                    req, None, 0, status="error", error=str(e)[:300]
                ))
                raise ProviderError("budget", str(e), e.status_code) from e

        from ..usage import (
            await_maybe,
            finish_usage_event,
            record_usage_event,
            start_usage_event,
        )

        def _provider_family() -> str:
            model_id = getattr(req, "model_id", None) or getattr(req, "model", "")
            return model_id.split(":", 1)[0] if ":" in model_id else "unknown"

        start = await start_usage_event(
            tenant_id=getattr(req, "tenant_id", None),
            provider=_provider_family(),
            model_id=getattr(req, "model_id", None),
            api_model=getattr(req, "model", None),
            purpose=getattr(req, "purpose", None),
            channel_id=getattr(req, "channel_id", None),
            ledger_id=reservation.id if reservation is not None else None,
        )

        t0 = time.monotonic()
        timeout_seconds = resolve_llm_timeout(getattr(req, "timeout_seconds", None))
        try:
            async with asyncio.timeout(timeout_seconds):
                resp = await self._complete(req)
        except asyncio.CancelledError:
            # External cancellation (worker shutdown/request abort): release
            # the hold and stamp the pending usage row before propagating, so
            # a cancelled call cannot strand wallet credit in `pending`.
            if reservation is not None:
                from ...billing.budget import settle

                await settle(reservation, 0, actual_micro_usd=0)
            await await_maybe(finish_usage_event(
                start,
                req,
                None,
                int((time.monotonic() - t0) * 1000),
                status="error",
                error="cancelled",
                cost_micro_usd=0,
                ledger_id=reservation.id if reservation is not None else None,
            ))
            raise
        except Exception as raw_error:
            error = (
                ProviderError(
                    self.name(),
                    f"request timed out after {timeout_seconds:g}s",
                    504,
                )
                if isinstance(raw_error, TimeoutError)
                else raw_error
            )
            if reservation is not None:
                from ...billing.budget import settle

                await settle(reservation, 0, actual_micro_usd=0)
            await await_maybe(finish_usage_event(
                start,
                req,
                None,
                int((time.monotonic() - t0) * 1000),
                status="error",
                error=str(error)[:300],
                cost_micro_usd=0,
                ledger_id=reservation.id if reservation is not None else None,
            ))
            if error is not raw_error:
                raise error from raw_error
            raise

        from ..usage import await_maybe
        from ...billing import pricing as _pricing

        await _pricing.ensure_fresh()
        usage = resp.usage or LLMUsage()
        actual_micro = _pricing.llm_charge_micro_usd(
            req.model_id or req.model,
            usage.prompt_tokens,
            usage.completion_tokens,
        )
        if reservation is not None:
            from ...billing.budget import settle

            await settle(
                reservation,
                0,
                actual_micro_usd=actual_micro,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
            )
        await await_maybe(finish_usage_event(
            start,
            req,
            resp,
            int((time.monotonic() - t0) * 1000),
            cost_micro_usd=actual_micro,
            ledger_id=reservation.id if reservation is not None else None,
        ))
        return resp

    @abstractmethod
    async def _complete(self, req: LLMRequest) -> LLMResponse:
        """Send a completion request to the provider."""
        ...

    @abstractmethod
    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        """Stream tokens from the provider."""
        ...

    @abstractmethod
    def name(self) -> str:
        ...
