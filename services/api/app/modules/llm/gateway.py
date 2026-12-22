"""The public LLM gateway.

Every model call in the product goes through this module. It owns:

* **resolution** — catalog model id -> provider key + provider-specific name
* **provider selection** — one shared provider instance per provider
* **budget** — ``complete`` pre-authorizes through ``LLMProvider.complete``
  and settles the real token cost; ``stream`` reserves around the provider
  iterator and settles the provider-reported usage chunk when available
  (estimated fallback otherwise). A ``tenant_id=None`` call is a system call
  and is never gated
* **metering** — one ``llm_usage_events`` row per call, streamed ones included

Feature modules must not import ``llm.providers`` directly. A hand-built
``provider.complete(LLMRequest(...))`` silently loses the required purpose,
the budget gate or the usage row — exactly the class of bug this module
exists to make impossible.

Resolution delegates to the LLM service so the admin's custom-model overlay
and the existing test seams keep working; it is imported lazily to avoid a
module cycle (``service`` imports this module for its own chat calls).
"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..billing.budget import (
    BudgetExhausted,
    BudgetUnavailable,
    reserve,
    settle,
)
from .providers import registry
from .providers.base import (
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    ProviderError,
    ToolCall,
    ToolDefinition,
    ToolParameter,
    merge_consecutive,
    resolve_llm_timeout,
)
from .usage import await_maybe, record_usage_event, start_usage_event

__all__ = [
    "LLMMessage",
    "LLMResponse",
    "LLMUsage",
    "ProviderError",
    "ResolvedModel",
    "ToolCall",
    "ToolDefinition",
    "ToolParameter",
    "complete",
    "ensure_usable",
    "merge_consecutive",
    "resolve_model",
    "resolve_tenant_model",
    "stream",
]

# Streamed completions do not return token usage. Estimate with the common
# 4-characters-per-token heuristic so the dashboard and the cost ledger still
# see the call; the purpose column makes the estimate attributable.
_STREAM_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class ResolvedModel:
    """A catalog model id mapped to the provider's own model name."""

    model_id: str
    api_model: str
    provider: str


def resolve_model(model_id: str) -> ResolvedModel:
    """Resolve a catalog model id (``groq:oss-120b``) to its API model."""
    from .service import _resolve_model

    api_model, provider = _resolve_model(model_id)
    return ResolvedModel(model_id=model_id, api_model=api_model, provider=provider)


def ensure_usable(model_id: str) -> ResolvedModel:
    """Resolve a model and fail now when its provider cannot be used.

    Callers that fall back across candidates (the databank agent) use this to
    skip disabled providers and missing keys before spending a request.
    """
    resolved = resolve_model(model_id)
    registry.get_provider_for_model(model_id)
    return resolved


async def resolve_tenant_model(db: AsyncSession, preferred: str | None = None) -> str:
    """The single model id a tenant may generate with.

    Raises ``ValueError`` when the admin has enabled nothing — there are no
    silent defaults or fallbacks.
    """
    from .service import resolve_tenant_model as _resolve

    # Preserve the one-argument call shape: a test double (and any caller)
    # that patches the service function may not accept ``preferred``.
    if preferred is None:
        return await _resolve(db)
    return await _resolve(db, preferred)


async def resolve_fast_model(db: AsyncSession) -> str | None:
    """The cheapest enabled model, for tiny classifications.

    None when nothing is enabled or nothing is priced: the caller then simply
    skips the cheap stage and runs the full model. The choice uses the same
    price table that bills the call, so an admin rate override is honoured.
    """
    from sqlalchemy import select as _select

    from ..billing import pricing
    from .models import ModelConfig

    rows = (
        await db.execute(_select(ModelConfig).where(ModelConfig.enabled.is_(True)))
    ).scalars().all()
    best: tuple[float, str] | None = None
    for row in rows:
        score = pricing.model_rate(pricing.LLM_INPUT, row.model_id) + pricing.model_rate(
            pricing.LLM_OUTPUT, row.model_id
        )
        if score <= 0:
            continue
        if best is None or score < best[0]:
            best = (score, row.model_id)
    return best[1] if best else None


def _build_request(
    *,
    model_id: str,
    resolved: ResolvedModel,
    messages: list[LLMMessage],
    purpose: str,
    system_prompt: str | None,
    temperature: float,
    max_tokens: int,
    stream: bool,
    tools: list[ToolDefinition] | None,
    tenant_id: str | None,
    channel_id: str | None,
    images: list[tuple[str, bytes]] | None = None,
    timeout_seconds: float | None = None,
) -> LLMRequest:
    return LLMRequest(
        model=resolved.api_model,
        messages=messages,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=stream,
        tools=tools or [],
        tenant_id=tenant_id,
        model_id=model_id,
        purpose=purpose,
        channel_id=channel_id,
        images=images or [],
        timeout_seconds=timeout_seconds,
    )


def strip_model_dashes(text: str | None) -> str | None:
    """Remove em/en dashes from model output.

    A prompt instruction alone is not a guarantee. Customer-facing model text
    must not carry the em dash (and its en dash sibling): it reads as templated
    machine prose. Commas/periods preserve the meaning with no style change.
    """
    if not text:
        return text
    return (
        text.replace("\u2014", ", ")
        .replace("\u2013", ", ")
        .replace(",  ", ", ")
        .replace(" , ", ", ")
    )


def _with_sanitized_content(response):
    """Copy a provider response with dash-free customer-visible text."""
    response.content = strip_model_dashes(response.content)
    return response


async def complete(
    *,
    model: str,
    messages: list[LLMMessage],
    purpose: str,
    system_prompt: str | None = None,
    temperature: float = 0.7,
    max_tokens: int = 1000,
    tools: list[ToolDefinition] | None = None,
    tenant_id: str | None = None,
    channel_id: str | None = None,
    images: list[tuple[str, bytes]] | None = None,
    timeout_seconds: float | None = None,
) -> LLMResponse:
    """One completion through the budgeted, metered path.

    ``purpose`` has no default: an LLM call nobody can attribute is a cost
    nobody budgeted for, so every caller must name its use. ``images`` is how
    multimodal callers (e.g. the banner photo check) attach inline image data
    without bypassing the metered path. ``timeout_seconds`` optionally lowers
    the provider-call ceiling for this request (see ``resolve_llm_timeout``).
    """
    await registry.ensure_provider_keys_fresh()
    # Plan entitlement: AI replies must be enabled for this tenant.
    if tenant_id:
        from ..billing.entitlements import check_feature
        await check_feature(tenant_id, "ai_replies")
    resolved = resolve_model(model)
    provider = registry.get_provider_for_model(model)
    req = _build_request(
        model_id=model,
        resolved=resolved,
        messages=messages,
        purpose=purpose,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=False,
        tools=tools,
        tenant_id=tenant_id,
        channel_id=channel_id,
        images=images,
        timeout_seconds=timeout_seconds,
    )
    try:
        return _with_sanitized_content(await provider.complete(req))
    except ProviderError as e:
        if e.status_code in (401, 403):
            # The cached client may hold a rotated key. Drop it and retry once
            # against a client rebuilt from the current database key.
            await registry.reset_provider(resolved.provider)
            retry_provider = registry.get_provider_for_model(model)
            return _with_sanitized_content(await retry_provider.complete(req))
        raise


async def stream(
    *,
    model: str,
    messages: list[LLMMessage],
    purpose: str,
    system_prompt: str | None = None,
    temperature: float = 0.7,
    max_tokens: int = 1000,
    tenant_id: str | None = None,
    channel_id: str | None = None,
    timeout_seconds: float | None = None,
) -> AsyncIterator[str]:
    """Yield a streamed completion through the budgeted, metered path.

    Providers report usage in their final chunk when asked (see
    ``LLMRequest.stream_usage``); the gateway settles that exact usage when
    present and otherwise estimates prompt tokens from the request and
    completion tokens from the characters streamed. The reservation is settled
    exactly once, in ``finally``, so a provider failure refunds it and a client
    disconnect still charges for what was delivered.
    """
    timeout_seconds = resolve_llm_timeout(timeout_seconds)
    await registry.ensure_provider_keys_fresh()
    # Plan entitlement: AI replies must be enabled for this tenant.
    if tenant_id:
        from ..billing.entitlements import check_feature
        await check_feature(tenant_id, "ai_replies")
    resolved = resolve_model(model)
    provider = registry.get_provider_for_model(model)
    req = _build_request(
        model_id=model,
        resolved=resolved,
        messages=messages,
        purpose=purpose,
        system_prompt=system_prompt,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=True,
        tools=None,
        tenant_id=tenant_id,
        channel_id=channel_id,
    )

    reservation = None
    if tenant_id:
        try:
            reservation = await reserve(tenant_id, model_id=model, purpose=purpose)
        except (BudgetExhausted, BudgetUnavailable) as e:
            raise ProviderError("budget", str(e), e.status_code) from e

    prompt_tokens = (
        len(system_prompt or "")
        + sum(len(m.content or "") for m in messages)
    ) // _STREAM_CHARS_PER_TOKEN

    start = await start_usage_event(
        tenant_id=tenant_id,
        provider=resolved.provider,
        model_id=model,
        api_model=resolved.api_model,
        purpose=purpose,
        channel_id=channel_id,
        ledger_id=reservation.id if reservation is not None else None,
    )

    parts: list[str] = []
    started = time.monotonic()
    completed = False
    failure: Exception | None = None

    async def _timed_stream_chunks(stream_provider):
        """Yield chunks under one provider-time deadline.

        The clock only runs while awaiting the provider's next chunk, not
        while the downstream consumer handles a yielded chunk, so a slow
        reader cannot turn normal streaming into a fake timeout.
        """
        deadline = time.monotonic() + timeout_seconds
        iterator = stream_provider.stream(req).__aiter__()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            try:
                async with asyncio.timeout(remaining):
                    chunk = await anext(iterator)
            except StopAsyncIteration:
                return
            if not chunk:
                continue
            parts.append(chunk)
            yield chunk

    def _timeout_error() -> ProviderError:
        return ProviderError(
            resolved.provider,
            f"request timed out after {timeout_seconds:g}s",
            504,
        )

    try:
        try:
            async for chunk in _timed_stream_chunks(provider):
                yield chunk
            completed = True
        except TimeoutError as timeout_exc:
            failure = _timeout_error()
            raise failure from timeout_exc
        except Exception as e:  # re-raised after the usage row and refund
            failure = e
            if (
                isinstance(e, ProviderError)
                and e.status_code in (401, 403)
                and not parts
            ):
                # Nothing has been streamed yet, so a retry cannot duplicate
                # text. Rebuild the client from the current database key and
                # try once.
                await registry.reset_provider(resolved.provider)
                try:
                    retry_provider = registry.get_provider_for_model(model)
                    req.stream_usage = None
                    async for chunk in _timed_stream_chunks(retry_provider):
                        yield chunk
                    completed = True
                    failure = None
                    return
                except TimeoutError as timeout_exc:
                    failure = _timeout_error()
                    raise failure from timeout_exc
                except Exception as retry_error:
                    failure = retry_error
                    raise
            raise
    finally:
        latency_ms = int((time.monotonic() - started) * 1000)
        text = "".join(parts)
        # Prefer the exact usage chunk captured on THIS request by the provider;
        # fall back to the char estimate when the provider sends no usage.
        stream_usage = getattr(req, "stream_usage", None)
        if stream_usage is not None and (stream_usage.prompt_tokens or stream_usage.completion_tokens):
            prompt_tokens = stream_usage.prompt_tokens
            completion_tokens = stream_usage.completion_tokens
        else:
            completion_tokens = (
                max(1, len(text) // _STREAM_CHARS_PER_TOKEN) if text else 0
            )
        from ..billing import pricing as _pricing

        await _pricing.ensure_fresh()
        actual_micro = (
            0
            if failure is not None
            else _pricing.llm_charge_micro_usd(
                model, prompt_tokens, completion_tokens
            )
        )
        if reservation is not None:
            await settle(
                reservation,
                0,
                actual_micro_usd=actual_micro,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        ledger_id = reservation.id if reservation is not None else None
        if start.active:
            if failure is not None:
                await await_maybe(record_usage_event(
                    req,
                    None,
                    latency_ms,
                    status="error",
                    error=str(failure)[:300],
                    cost_micro_usd=0,
                    ledger_id=ledger_id,
                    existing_id=start.event_id,
                ))
            elif completed or text:
                await await_maybe(record_usage_event(
                    req,
                    LLMResponse(
                        content=text,
                        provider=resolved.provider,
                        model=resolved.api_model,
                        usage=LLMUsage(
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            total_tokens=prompt_tokens + completion_tokens,
                        ),
                        finish_reason="stop" if completed else "cancelled",
                    ),
                    latency_ms,
                    status="ok" if completed else "cancelled",
                    cost_micro_usd=actual_micro,
                    ledger_id=ledger_id,
                    existing_id=start.event_id,
                ))
