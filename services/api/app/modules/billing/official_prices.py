"""Official provider prices, for the admin price comparison.

OpenRouter resells every model at its own published price and exposes the
list publicly (no key): ``GET https://openrouter.ai/api/v1/models`` returns
``pricing.prompt`` / ``pricing.completion`` in USD per token.

This is reference data only: it is shown next to our editable rates so an
admin can see whether a custom rate is above or BELOW what we actually pay.
Nothing here touches the billing path, so a failed fetch costs nothing.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import httpx

from ..redis.service import cache_get, cache_set

logger = logging.getLogger(__name__)

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
# Provider price lists change rarely; a day keeps the page honest without
# hammering the provider.
CACHE_KEY = "pricing:official:openrouter"
CACHE_TTL_SECONDS = 24 * 60 * 60
FETCH_TIMEOUT_SECONDS = 10.0


def _cents_per_million(usd_per_token: str | float | None) -> float:
    """USD per token -> cents per 1M tokens (the unit our rates use)."""
    try:
        usd = float(usd_per_token or 0)
    except (TypeError, ValueError):
        return 0.0
    return round(usd * 1_000_000 * 100, 4)


def _parse(payload: dict) -> list[dict]:
    models = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        pricing = item.get("pricing") or {}
        models.append(
            {
                "id": str(item["id"]),
                "name": str(item.get("name") or item["id"]),
                "input_cents_per_million": _cents_per_million(pricing.get("prompt")),
                "output_cents_per_million": _cents_per_million(pricing.get("completion")),
            }
        )
    models.sort(key=lambda model: model["id"])
    return models


async def openrouter_prices(*, refresh: bool = False) -> dict:
    """Official OpenRouter model prices, cached for a day.

    Returns ``{"source", "fetched_at", "models"}``; ``source`` is
    ``"unavailable"`` with an empty list when the provider cannot be reached
    and nothing is cached. Never raises: this is a reference panel, not a
    billing dependency.
    """
    if not refresh:
        try:
            cached = await cache_get(CACHE_KEY)
            if cached:
                return json.loads(cached)
        except Exception:  # noqa: BLE001 - cache is optional
            pass

    try:
        async with httpx.AsyncClient(timeout=FETCH_TIMEOUT_SECONDS) as client:
            resp = await client.get(OPENROUTER_MODELS_URL)
        resp.raise_for_status()
        result = {
            "source": "openrouter",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "models": _parse(resp.json() if isinstance(resp.json(), dict) else {}),
        }
    except Exception as exc:  # noqa: BLE001 - never break the admin page
        logger.warning("Official OpenRouter prices unavailable: %s", exc)
        return {
            "source": "unavailable",
            "fetched_at": None,
            "models": [],
            "error": str(exc)[:200],
        }

    try:
        await cache_set(CACHE_KEY, json.dumps(result), CACHE_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        pass
    return result


async def sync_configured_openrouter_rates(
    db, *, refresh: bool = False
) -> dict:
    """Apply official OpenRouter prices to configured OpenRouter models.

    Replaces family-level estimates with exact ``provider:model`` overrides
    for models the admin has configured (catalog or custom ``ModelConfig``
    rows whose provider is openrouter). Models missing from the official list
    are reported, never guessed.
    """
    from sqlalchemy import select

    from ..llm.models import ModelConfig
    from ..llm.providers.catalog import MODELS
    from . import pricing

    prices = await openrouter_prices(refresh=refresh)
    if prices.get("source") != "openrouter":
        return {
            "source": prices.get("source") or "unavailable",
            "fetched_at": prices.get("fetched_at"),
            "updated": 0,
            "missing": [],
            "error": prices.get("error"),
        }
    by_official_id = {
        str(m["id"]): m for m in prices.get("models") or [] if m.get("id")
    }
    by_short_id: dict[str, dict] = {}
    for official_id, model in by_official_id.items():
        by_short_id.setdefault(official_id.rsplit("/", 1)[-1], model)
    configured: dict[str, tuple[str, str]] = {}
    for info in MODELS:
        if info.provider == "openrouter":
            configured[info.id] = (info.id, info.api_model)
    rows = (await db.execute(select(ModelConfig))).scalars().all()
    for row in rows:
        model_id = str(row.model_id or "")
        provider = (row.provider or model_id.split(":", 1)[0]).lower()
        if provider == "openrouter" or model_id.startswith("openrouter:"):
            suffix = model_id.split(":", 1)[1] if ":" in model_id else model_id
            api_model = row.api_model or suffix
            configured[model_id] = (model_id, api_model)
    entries: list[tuple[str, str, float]] = []
    missing: list[str] = []
    for model_id in sorted(configured):
        _id, api_model = configured[model_id]
        official = by_official_id.get(api_model) or by_short_id.get(
            api_model.rsplit("/", 1)[-1]
        )
        if official is None:
            missing.append(api_model)
            continue
        entries.append((
            pricing.LLM_INPUT, model_id,
            float(official["input_cents_per_million"]),
        ))
        entries.append((
            pricing.LLM_OUTPUT, model_id,
            float(official["output_cents_per_million"]),
        ))
    saved = await pricing.save_rates_bulk(db, entries)
    return {
        "source": "openrouter",
        "fetched_at": prices.get("fetched_at"),
        "updated": saved // 2,
        "missing": missing,
    }
