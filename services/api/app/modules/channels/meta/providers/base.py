"""Meta provider adapter interface (WhatsApp / Facebook / Instagram)."""
import asyncio
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from .....config import settings


class MetaAPIError(Exception):
    """Provider failure with a separate client-safe message.

    Upstream response bodies routinely contain hostnames, IDs or token
    fragments. ``str(self)`` keeps the full text for logs; ``self.public`` is
    what routers may put in an HTTP response. Curated errors (rate pacing,
    missing config) are safe by default and need no override.
    """

    def __init__(self, message: str, status_code: int = 502, payload: dict | None = None,
                 *, public: str | None = None, retry_after: float | None = None):
        self.status_code = status_code
        self.payload = payload or {}
        self.public = public or message
        # Seconds from Meta's Retry-After header, when present on a 429/503.
        self.retry_after = retry_after
        super().__init__(message)


class MetaTransportError(MetaAPIError):
    """Meta was unreachable — the connect phase failed after bounded retries.

    Carries status 503 so every existing ``status_code >= 500`` transient
    branch (consumer reply sites, the lead-action worker, the events worker's
    generic retry) treats it as retryable. Raised only for connect-phase
    failures: the request provably never reached Meta, so a retry cannot
    double-send.
    """

    def __init__(self, message: str, payload: dict | None = None):
        super().__init__(message, 503, payload)


class MetaAmbiguousError(Exception):
    """The request reached (or may have reached) Meta, but the outcome is
    unknown — read timeout, connection broke mid-response, write error.

    Never auto-retried: Meta's send API has no idempotency key, so a blind
    retry can double-message a customer. Callers keep their pending row and
    re-raise so the events worker files the event ``ambiguous`` (terminal) —
    the same doctrine lead_action_worker applies to follow-up nudges.
    """


class MetaPermanentError(Exception):
    """Config/credential problem — retrying cannot help."""

    def __init__(self, message: str, status_code: int = 400):
        self.status_code = status_code
        super().__init__(message)


# Transport policy for _graph. Connect-phase failures are retried in place
# with a small capped backoff: the request provably never left, so a bounded
# retry cannot double-send. Once the request is on the wire (read timeouts,
# broken responses, write errors) the outcome is unknown and is raised as
# MetaAmbiguousError — retry decisions belong to the callers' taxonomy
# (transient/permanent/ambiguous in the events worker), not to the HTTP
# layer. HTTP-level 429/5xx are answered by Meta, so they surface as plain
# MetaAPIError and keep their caller-specific handling.
TRANSIENT_CONNECT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout)
GRAPH_CONNECT_ATTEMPTS = 3
GRAPH_CONNECT_BACKOFF_SECONDS = (0.5, 1.5)

# Caller-level retry for failures that provably never became a Meta message:
# connect failures carrying MetaTransportError and HTTP 429. Bounded so one
# noisy event cannot pin a consumer, and Retry-After is honored up to a cap
# (a larger provider backoff surfaces as a visible failed row instead of
# sleeping the whole consumer partition for minutes).
META_PROVABLY_UNSENT_ATTEMPTS = 3
META_RETRY_AFTER_DEFAULT_SECONDS = 0.5
META_RETRY_AFTER_MAX_SECONDS = 5.0


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After header -> non-negative seconds (delta or HTTP-date)."""
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


async def call_with_provably_unsent_retry(send_call):
    """Invoke one provider send, retrying only provably-unsent failures.

    Meta's send API has no idempotency key, so a mid-flight error
    (MetaAmbiguousError) is never retried here. Connect failures and 429s
    were answered before any message existed. Everything else raises to the
    caller's normal failed-row path.
    """
    for attempt in range(META_PROVABLY_UNSENT_ATTEMPTS):
        try:
            return await send_call()
        except MetaAmbiguousError:
            raise
        except MetaTransportError:
            if attempt == META_PROVABLY_UNSENT_ATTEMPTS - 1:
                raise
            await asyncio.sleep(
                META_RETRY_AFTER_DEFAULT_SECONDS * (2 ** attempt)
            )
        except MetaAPIError as exc:
            if exc.status_code != 429 or attempt == META_PROVABLY_UNSENT_ATTEMPTS - 1:
                raise
            wait = (
                exc.retry_after
                if exc.retry_after is not None
                else META_RETRY_AFTER_DEFAULT_SECONDS * (2 ** attempt)
            )
            await asyncio.sleep(
                min(max(wait, 0.0), META_RETRY_AFTER_MAX_SECONDS)
            )
    raise AssertionError("unreachable")


def meta_object_missing(exc: MetaAPIError) -> bool:
    """True when Graph says the target object no longer exists.

    Meta returns error code 100 / subcode 33 ("Object does not exist") for a
    deleted comment or one the token can no longer see. Callers use this to
    reconcile stale local rows instead of surfacing a 502.
    """
    err = {}
    if isinstance(exc.payload, dict):
        candidate = exc.payload.get("error")
        if isinstance(candidate, dict):
            err = candidate
    if err.get("code") == 100 and err.get("error_subcode") == 33:
        return True
    message = str(err.get("message") or "").lower()
    return "does not exist" in message and "cannot be loaded" in message


def graph_base() -> str:
    return f"https://graph.facebook.com/{settings.META_GRAPH_API_VERSION or 'v26.0'}"


@dataclass
class DiscoveredAsset:
    """One asset found on the provider side, awaiting tenant selection."""

    asset_type: str  # waba | phone_number | page | ig_account
    external_asset_id: str
    parent_external_id: str | None = None
    name: str | None = None
    username: str | None = None
    phone: str | None = None
    extra: dict = field(default_factory=dict)


class MetaProviderAdapter(ABC):
    provider: str = ""

    def __init__(self):
        self._http = httpx.AsyncClient(timeout=20.0)

    async def close(self) -> None:
        await self._http.aclose()

    @abstractmethod
    def build_auth_entry(self, state: str) -> dict:
        """Return connect entry: {auth_url} or {fb_app_id, fb_config_id, ...}."""

    @abstractmethod
    async def exchange_code(self, code: str, redirect_uri: str | None = None) -> dict:
        """Exchange an auth code for credentials. Returns token fields."""

    @abstractmethod
    async def discover_assets(self, credentials: dict) -> list[DiscoveredAsset]:
        """List connectable assets for the authorized business."""

    @abstractmethod
    async def validate_connection(self, connection, credentials: dict) -> tuple[bool, str]:
        """Lightweight health check. Returns (ok, detail)."""

    async def _graph(
        self, method: str, path: str, token: str, **kwargs
    ) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {token}"
        url = f"{graph_base()}{path}"
        for attempt in range(GRAPH_CONNECT_ATTEMPTS):
            try:
                resp = await self._http.request(method, url, headers=headers, **kwargs)
                break
            except TRANSIENT_CONNECT_ERRORS as exc:
                if attempt == GRAPH_CONNECT_ATTEMPTS - 1:
                    raise MetaTransportError(
                        f"Meta Graph {method} {path} unreachable after "
                        f"{GRAPH_CONNECT_ATTEMPTS} attempts: {exc}"
                    ) from exc
                base = GRAPH_CONNECT_BACKOFF_SECONDS[
                    min(attempt, len(GRAPH_CONNECT_BACKOFF_SECONDS) - 1)
                ]
                await asyncio.sleep(base * random.uniform(0.5, 1.5))
            except httpx.HTTPError as exc:
                # On the wire: the send may have landed. The honest answer is
                # "unknown" — callers file it ambiguous instead of retrying.
                raise MetaAmbiguousError(
                    f"Meta Graph {method} {path} failed mid-flight: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
        if resp.status_code >= 400:
            resp_headers = getattr(resp, "headers", None)
            retry_after = (
                parse_retry_after(resp_headers.get("retry-after"))
                if hasattr(resp_headers, "get")
                else None
            )
            payload: dict = {}
            if hasattr(resp, "json"):
                try:
                    body = resp.json()
                    if isinstance(body, dict):
                        payload = body
                except ValueError:
                    payload = {}
            raise MetaAPIError(
                f"Meta Graph {method} {path} failed ({resp.status_code}): "
                f"{resp.text[:300]}",
                resp.status_code,
                payload=payload,
                public="The provider rejected the request. Check the connection and try again.",
                retry_after=retry_after,
            )
        return resp

    async def publish_post(
        self,
        token: str,
        asset_id: str,
        method: str,
        media_url: str | None,
        media_type: str | None,
        caption: str,
        description: str,
        scheduled_at: str | None,
    ) -> dict:
        """Publish one post to one destination+format.

        Subclasses implement the provider-specific Graph API call.
        Returns a provider-native result dict.
        """
        raise NotImplementedError(f"{self.provider} does not implement publish_post")
