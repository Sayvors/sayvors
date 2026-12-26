"""Guarded MCP tool registration: scopes, audit, rate limits, output bound.

Every tool passes through one wrapper so security and audit policy lives in
one place and no tool body can bypass it:

* tenant comes from the credential context (``current_tenant()``), never args;
* the tool's required scope must be present or the call is refused with an
  MCP tool error before any data is read;
* per-credential sliding-window rate limits (reads fail open with a warning
  when Redis is unavailable because they are bounded and read-only; write
  classes fail closed);
* output is capped at ``MAX_TOOL_OUTPUT_CHARS`` with an explicit truncation
  note; and
* every call writes an ``mcp_tool_calls`` audit row with redacted arguments.

Audit is best-effort for read tools (a logging failure must not fail a read).
Phase 2/3 draft, write and publish tools will also persist their own durable
approval/action record in the action transaction; that record remains the
authoritative audit trail for side-effecting calls.
"""
from __future__ import annotations

import base64
import functools
import inspect
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any, Self

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations

from ..auth.rate_limit import rate_limit
from .auth import current_credential, current_scopes, current_tenant
from .constants import (
    DRAFT_SCOPE,
    PUBLISH_SCOPE,
    READ_SCOPE,
    SUPPORTED_SCOPES,
    WRITE_SCOPE,
)
from .instance import mcp
from .scope import location_scope_denial, scoped_tool_allowed
from .widgets import WIDGET_RESOURCE_BY_TOOL, StructuredText

logger = logging.getLogger(__name__)

MAX_TOOL_OUTPUT_CHARS = 20_000
MAX_AUDIT_ARG_CHARS = 120
MAX_CURSOR_CHARS = 512

# Per-credential sliding windows. Reads are generous and fail open on Redis
# failure (bounded, read-only); draft/write/publish classes fail closed.
READ_RATE_LIMIT_PER_MINUTE = 60
READ_RATE_LIMIT_PER_HOUR = 600
DRAFT_RATE_LIMIT_PER_MINUTE = 20
WRITE_RATE_LIMIT_PER_MINUTE = 30
PUBLISH_RATE_LIMIT_PER_MINUTE = 10

_RATE_LIMITS_BY_SCOPE: dict[str, tuple[int, int]] = {
    DRAFT_SCOPE: (DRAFT_RATE_LIMIT_PER_MINUTE, 60),
    WRITE_SCOPE: (WRITE_RATE_LIMIT_PER_MINUTE, 60),
    PUBLISH_SCOPE: (PUBLISH_RATE_LIMIT_PER_MINUTE, 60),
}

_TRUNCATION_NOTE = (
    "\n\n[truncated: {omitted:,} of {total:,} characters omitted; "
    "narrow the filters and retry]"
)

# Tools that expose a plan-gated product surface. The HTTP API enforces the
# same keys; this map closes the MCP/Muse path so a client cannot bypass the
# tenant's plan. Keys must match FEATURE_CATALOG in billing/features.py.
TOOL_FEATURE_GATES: dict[str, str] = {
    # Growth+: Guard monitoring and photo alerts.
    "sayvors_guard_status": "guard",
    "sayvors_guard_performance_history": "guard",
    "sayvors_list_guard_changes": "guard",
    "sayvors_monitor_location": "guard",
    "sayvors_check_guard_now": "guard",
    "sayvors_acknowledge_guard_changes": "guard",
    "sayvors_request_guard_restore": "guard",
    # Enterprise: Brand Protection scans, guide and evidence packet.
    "sayvors_guard_brand_profile": "brand_protection",
    "sayvors_update_guard_brand_profile": "brand_protection",
    "sayvors_add_guard_brand_keyword": "brand_protection",
    "sayvors_remove_guard_brand_keyword": "brand_protection",
    "sayvors_guard_brand_status": "brand_protection",
    "sayvors_guard_brand_alerts": "brand_protection",
    "sayvors_guard_brand_scans": "brand_protection",
    "sayvors_guard_brand_scan": "brand_protection",
    "sayvors_guard_alert_report_guide": "brand_protection",
    "sayvors_guard_alert_evidence_packet": "brand_protection",
    "sayvors_run_guard_brand_scan": "brand_protection",
    "sayvors_update_guard_alert_status": "brand_protection",
    "sayvors_whitelist_guard_alert": "brand_protection",
    # Growth+: social inbox, WhatsApp and leads.
    "sayvors_inbox_summary": "social_inbox",
    "sayvors_list_conversations": "social_inbox",
    "sayvors_get_conversation": "social_inbox",
    "sayvors_list_message_templates": "social_inbox",
    "sayvors_social_overview": "social_inbox",
    "sayvors_list_comments": "social_inbox",
    "sayvors_list_mentions": "social_inbox",
    "sayvors_draft_dm_reply": "social_inbox",
    "sayvors_draft_comment_reply": "social_inbox",
    "sayvors_draft_mention_reply": "social_inbox",
    "sayvors_request_dm_reply_publish": "social_inbox",
    "sayvors_request_comment_reply_publish": "social_inbox",
    "sayvors_request_comment_moderation": "social_inbox",
    "sayvors_request_mention_reply_publish": "social_inbox",
    "sayvors_list_leads": "leads",
    # Growth+: review requests.
    "sayvors_draft_review_request": "review_requests",
    "sayvors_request_review_request_send": "review_requests",
    # Core+: reports.
    "sayvors_list_reports": "reports",
    "sayvors_get_report": "reports",
    "sayvors_trigger_report": "reports",
    # Enterprise: POS integration surfaces.
    "sayvors_foodics_summary": "integrations_api",
    "sayvors_foodics_menu": "integrations_api",
    "sayvors_foodics_branches": "integrations_api",
    "sayvors_order_lookup": "integrations_api",
    "sayvors_order_context": "integrations_api",
}  # 44 tools mapped


async def _feature_allowed(tenant_id: str, feature: str) -> tuple[bool, str]:
    """Fail-closed plan check for a guarded MCP tool.

    Returns (allowed, plan_slug). A DB failure denies rather than allowing
    free use, matching billing.entitlements.check_feature.
    """
    try:
        from ...database import async_session
        from ..billing.entitlements import get_entitlements

        async with async_session() as db:
            ent = await get_entitlements(tenant_id, db)
            return ent.has_feature(feature), ent.plan_slug
    except Exception as exc:  # noqa: BLE001 - fail closed on entitlement lookup
        logger.warning(
            "MCP entitlement check failed tenant=%s feature=%s: %s",
            tenant_id,
            feature,
            exc,
        )
        return False, "unknown"


def annotations_for(
    *,
    read_only: bool,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
) -> ToolAnnotations:
    return ToolAnnotations(
        read_only_hint=read_only,
        destructive_hint=destructive,
        idempotent_hint=idempotent,
        open_world_hint=open_world,
    )


def escape_cell(value: object) -> str:
    """One markdown table cell: strip control chars and table separators."""
    text = "" if value is None else str(value)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = text.replace("|", "/")
    return re.sub(r"\s+", " ", text).strip()


def encode_cursor(payload: dict[str, Any]) -> str:
    """Opaque, URL-safe cursor for keyset-paginated list tools."""
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    """Decode an opaque cursor; raises ValueError on malformed/tampered input."""
    if not isinstance(cursor, str) or not cursor or len(cursor) > MAX_CURSOR_CHARS:
        raise ValueError("invalid cursor")
    padded = cursor + "=" * ((4 - len(cursor) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError("invalid cursor") from exc
    if not isinstance(data, dict):
        raise ValueError("invalid cursor")
    return data


def truncate_output(output: str) -> str:
    """Cap tool output with an explicit note so a client never gets a huge blob."""
    if len(output) <= MAX_TOOL_OUTPUT_CHARS:
        return output
    total = len(output)
    omitted = total - MAX_TOOL_OUTPUT_CHARS
    note = _TRUNCATION_NOTE.format(omitted=omitted, total=total)
    keep = max(0, MAX_TOOL_OUTPUT_CHARS - len(note))
    return output[:keep] + note


def _summarise_args(
    signature: inspect.Signature, positional: tuple, keywords: dict
) -> dict[str, Any]:
    """Redacted argument summary for the audit row (ids/filters/limits only)."""
    try:
        bound = signature.bind_partial(*positional, **keywords)
        bound.apply_defaults()
    except Exception:  # noqa: BLE001 - malformed call is rejected by the SDK
        return {}
    summary: dict[str, Any] = {}
    for key, value in bound.arguments.items():
        if value is None or isinstance(value, (bool, int, float)):
            summary[key] = value
        elif isinstance(value, str):
            summary[key] = value[:MAX_AUDIT_ARG_CHARS]
        elif isinstance(value, (list, tuple, set)):
            summary[key] = {"count": len(value)}
        elif isinstance(value, dict):
            summary[key] = {"keys": sorted(str(k) for k in value)[:20]}
        else:
            summary[key] = {"type": type(value).__name__}
    return summary


async def _audit(
    *,
    tenant_id: str,
    credential,
    tool_name: str,
    scope_used: str,
    arguments: dict[str, Any],
    status: str,
    duration_ms: int,
    result_chars: int,
    error_code: str | None = None,
) -> None:
    from ...database import async_session
    from .models import McpToolCall

    try:
        async with async_session() as db:
            db.add(
                McpToolCall(
                    tenant_id=tenant_id,
                    credential_kind=credential.kind if credential else "direct",
                    credential_id=credential.credential_id if credential else None,
                    client_id=credential.client_id if credential else None,
                    tool_name=tool_name[:80],
                    scope_used=scope_used,
                    args=arguments,
                    status=status,
                    duration_ms=max(0, int(duration_ms)),
                    result_chars=max(0, int(result_chars)),
                    error_code=error_code,
                )
            )
            await db.commit()
    except Exception as exc:  # noqa: BLE001 - audit failure must not hide tool behavior
        logger.warning(
            "MCP audit write failed tenant=%s tool=%s status=%s: %s",
            tenant_id, tool_name, status, exc,
        )


def _credential_key(tenant_id: str, credential) -> str:
    if credential is not None and credential.credential_id:
        return f"{credential.kind}:{credential.credential_id}"
    # Direct in-process callers/tests have no credential row; key by tenant.
    return f"direct:{tenant_id}"


async def _within_rate_limits(
    tenant_id: str, credential, required_scope: str
) -> bool:
    key_base = _credential_key(tenant_id, credential)
    if required_scope == READ_SCOPE:
        checks = (
            (f"mcp:rl:read:min:{key_base}", READ_RATE_LIMIT_PER_MINUTE, 60),
            (f"mcp:rl:read:hour:{key_base}", READ_RATE_LIMIT_PER_HOUR, 3600),
        )
        # Bounded read-only calls may proceed if Redis is unavailable; the
        # failure is already logged by rate_limit().
        fail_closed = False
    else:
        limit, window = _RATE_LIMITS_BY_SCOPE.get(
            required_scope, (WRITE_RATE_LIMIT_PER_MINUTE, 60)
        )
        checks = ((f"mcp:rl:{required_scope}:min:{key_base}", limit, window),)
        # Side-effecting classes fail closed on a rate-limit store outage.
        fail_closed = True
    for key, max_requests, window in checks:
        if not await rate_limit(
            key, max_requests, window, fail_closed=fail_closed
        ):
            return False
    return True


def _scope_denial(required_scope: str, granted: frozenset[str]) -> str:
    names = " ".join(scope for scope in SUPPORTED_SCOPES if scope in granted)
    return (
        f"Permission denied: this MCP connection requires scope "
        f"'{required_scope}' (granted: {names or 'none'})."
    )


class ImageText(str):
    """Tool text output carrying inline image bytes and structured metadata.

    Direct Python callers get the familiar string (plus attributes); MCP
    clients receive a CallToolResult with TextContent + ImageContent so the
    chart renders inline without needing a browser or external CDN.
    """

    structured_content: dict[str, Any]
    images: list[tuple[str, bytes]]

    def __new__(
        cls,
        text: str,
        structured_content: dict[str, Any] | None,
        images: list[tuple[str, bytes]],
    ) -> Self:
        instance = super().__new__(cls, text)
        instance.structured_content = structured_content or {}
        instance.images = images
        return instance


def guarded(
    fn: Callable,
    *,
    required_scope: str,
    read_only: bool,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
) -> Callable:
    """Wrap one tool function with the scope/rate-limit/audit/output policy."""
    signature = inspect.signature(fn)
    tool_name = fn.__name__[:80]

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        # Tenant first: existing direct-call tests expect RuntimeError when no
        # tenant context is set, before any audit/rate-limit work can happen.
        tenant = current_tenant()
        started = time.perf_counter()
        credential = current_credential()
        arguments = _summarise_args(signature, args, kwargs)
        scopes = current_scopes()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        if required_scope not in scopes:
            await _audit(
                tenant_id=tenant,
                credential=credential,
                tool_name=tool_name,
                scope_used=required_scope,
                arguments=arguments,
                status="denied",
                duration_ms=elapsed_ms(),
                result_chars=0,
                error_code="scope_denied",
            )
            raise ToolError(_scope_denial(required_scope, scopes))

        if not scoped_tool_allowed(tool_name):
            await _audit(
                tenant_id=tenant,
                credential=credential,
                tool_name=tool_name,
                scope_used=required_scope,
                arguments=arguments,
                status="denied",
                duration_ms=elapsed_ms(),
                result_chars=0,
                error_code="location_scope_denied",
            )
            raise ToolError(location_scope_denial(tool_name))

        required_feature = TOOL_FEATURE_GATES.get(tool_name)
        if required_feature:
            allowed, plan_slug = await _feature_allowed(tenant, required_feature)
            if not allowed:
                await _audit(
                    tenant_id=tenant,
                    credential=credential,
                    tool_name=tool_name,
                    scope_used=required_scope,
                    arguments=arguments,
                    status="denied",
                    duration_ms=elapsed_ms(),
                    result_chars=0,
                    error_code="feature_denied",
                )
                raise ToolError(
                    f"Plan access denied: '{required_feature}' is not included "
                    f"in plan '{plan_slug}'. Upgrade in Sayvors to use this tool."
                )

        if not await _within_rate_limits(tenant, credential, required_scope):
            await _audit(
                tenant_id=tenant,
                credential=credential,
                tool_name=tool_name,
                scope_used=required_scope,
                arguments=arguments,
                status="denied",
                duration_ms=elapsed_ms(),
                result_chars=0,
                error_code="rate_limited",
            )
            raise ToolError(
                "Rate limit exceeded for this MCP connection; retry shortly."
            )

        try:
            result = await fn(*args, **kwargs)
        except Exception as exc:
            await _audit(
                tenant_id=tenant,
                credential=credential,
                tool_name=tool_name,
                scope_used=required_scope,
                arguments=arguments,
                status="error",
                duration_ms=elapsed_ms(),
                result_chars=0,
                error_code=type(exc).__name__[:64],
            )
            raise

        structured = getattr(result, "structured_content", None)
        output = result if isinstance(result, str) else str(result)
        output = truncate_output(output)
        await _audit(
            tenant_id=tenant,
            credential=credential,
            tool_name=tool_name,
            scope_used=required_scope,
            arguments=arguments,
            status="ok",
            duration_ms=elapsed_ms(),
            result_chars=len(output),
        )
        if isinstance(result, ImageText):
            return ImageText(output, structured, result.images)
        if isinstance(structured, dict):
            return StructuredText(output, structured)
        return output

    return wrapper


def _image_adapter(fn: Callable) -> Callable:
    """Turn an ImageText result into MCP Text + Image content blocks."""

    @functools.wraps(fn)
    async def adapter(*args, **kwargs):
        result = await fn(*args, **kwargs)
        if not isinstance(result, ImageText):
            return str(result)
        content: list[TextContent | ImageContent] = [
            TextContent(type="text", text=str(result))
        ]
        for mime_type, raw in result.images:
            content.append(
                ImageContent(
                    type="image",
                    data=base64.b64encode(raw).decode("ascii"),
                    mimeType=mime_type,
                )
            )
        return CallToolResult(
            content=content,
            structured_content=result.structured_content or None,
        )

    return adapter


def _widget_adapter(fn: Callable) -> Callable:
    """Expose a widget-backed tool's structured data without changing its text.

    The original wrapped function still returns a string subclass for direct
    callers/tests; MCP clients get a CallToolResult carrying the same text plus
    ``structuredContent`` only when the tool produced one.
    """

    @functools.wraps(fn)
    async def adapter(*args, **kwargs):
        result = await fn(*args, **kwargs)
        structured = getattr(result, "structured_content", None)
        if not isinstance(structured, dict):
            return str(result)
        return CallToolResult(
            content=[TextContent(type="text", text=str(result))],
            structured_content=structured,
        )

    return adapter


def _register(
    fn: Callable,
    *,
    required_scope: str,
    read_only: bool,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
    rich_content: bool = False,
):
    wrapped = guarded(
        fn,
        required_scope=required_scope,
        read_only=read_only,
        destructive=destructive,
        idempotent=idempotent,
        open_world=open_world,
    )
    annotations = annotations_for(
        read_only=read_only,
        destructive=destructive,
        idempotent=idempotent,
        open_world=open_world,
    )
    resource_uri = WIDGET_RESOURCE_BY_TOOL.get(fn.__name__)
    if resource_uri:
        # Register the adapter for MCP (text + structuredContent) and keep
        # returning the guarded string wrapper for direct Python callers.
        mcp.tool(
            annotations=annotations,
            meta={"ui": {"resourceUri": resource_uri, "visibility": ["model", "app"]}},
            structured_output=False,
        )(_widget_adapter(wrapped))
        return wrapped
    if rich_content:
        mcp.tool(annotations=annotations, structured_output=False)(
            _image_adapter(wrapped)
        )
        return wrapped
    return mcp.tool(annotations=annotations)(wrapped)


def register_read_tool(fn: Callable):
    """Register a read-only tool requiring ``sayvors:read``."""
    return _register(fn, required_scope=READ_SCOPE, read_only=True)


def register_image_read_tool(fn: Callable):
    """Register a ``sayvors:read`` tool that returns inline images + text."""
    return _register(fn, required_scope=READ_SCOPE, read_only=True, rich_content=True)


def register_draft_tool(fn: Callable):
    """Register a draft-creating tool requiring ``sayvors:draft``."""
    return _register(fn, required_scope=DRAFT_SCOPE, read_only=False, idempotent=True)


def register_write_tool(fn: Callable):
    """Register a routine internal write tool requiring ``sayvors:write``."""
    return _register(
        fn,
        required_scope=WRITE_SCOPE,
        read_only=False,
        destructive=True,
        idempotent=True,
    )


def register_publish_request_tool(fn: Callable):
    """Register a request-only publish/send tool requiring ``sayvors:publish``."""
    return _register(
        fn,
        required_scope=PUBLISH_SCOPE,
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=True,
    )
