"""MCP plan-access gate.

The MCP connector is included on every active Sayvors plan (free trial, starter,
pro, growth, enterprise and custom/promo plans). Access is denied whenever the
workspace has no live plan: a lapsed paid term, an expired/canceled subscription
or an ended free trial. Non-MCP features keep their existing entitlement
fallback; this gate only protects MCP transport, OAuth consent/token issuance
and MCP-originated execution.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_ACCESS_REASON_MESSAGES: dict[str, str] = {
    "trial_ended": (
        "The Sayvors free trial for this workspace has ended. "
        "Choose a plan in Sayvors to continue using MCP."
    ),
    "plan_expired": (
        "The Sayvors plan for this workspace has expired. "
        "Renew in Sayvors to continue using MCP."
    ),
    "canceled": (
        "The Sayvors plan for this workspace is no longer active. "
        "Renew in Sayvors to continue using MCP."
    ),
    "subscription_inactive": (
        "MCP is unavailable because this workspace has no active Sayvors plan. "
        "Renew in Sayvors to continue."
    ),
}


@dataclass(frozen=True)
class McpAccess:
    allowed: bool
    reason: str
    message: str = ""

    @property
    def http_status(self) -> int:
        # A verification failure is transient; everything else is a final
        # plan/entitlement denial.
        return 503 if self.reason == "access_check_failed" else 403


def plan_error_detail(access: McpAccess) -> str:
    """Stable prefix lets the web consent screen show localized copy."""
    return f"plan_inactive: {access.message}"


async def check_mcp_access(db: AsyncSession, tenant_id: str) -> McpAccess:
    """Resolve live plan access, failing closed on any lookup error.

    Called once per authenticated MCP request and at every credential/action
    issuance point. The query is indexed by tenant and returns a single row, so
    it scales without per-user scans or unbounded caches.
    """
    from ..billing.entitlements import get_plan_access

    try:
        state = await get_plan_access(tenant_id, db)
    except Exception:
        logger.exception("MCP plan access check failed tenant=%s", tenant_id)
        return McpAccess(
            allowed=False,
            reason="access_check_failed",
            message=(
                "Could not verify this workspace's Sayvors plan. "
                "Try again shortly."
            ),
        )
    if state.active:
        return McpAccess(allowed=True, reason=state.reason)
    reason = state.reason
    message = _ACCESS_REASON_MESSAGES.get(reason)
    if message is None:
        message = _ACCESS_REASON_MESSAGES["subscription_inactive"]
    return McpAccess(allowed=False, reason=reason, message=message)
