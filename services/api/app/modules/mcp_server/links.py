"""Absolute public links used by MCP prompts, resources and docs.

MCP clients often run outside the Sayvors browser, so deep links in tool and
resource output must be absolute. ``FRONTEND_URL`` is the configured public
web origin; when it is empty (local script context) the caller receives the
same site-relative path the UI already uses.
"""
from __future__ import annotations

from ...config import settings


def app_origin() -> str:
    return (settings.FRONTEND_URL or "").strip().rstrip("/")


def api_origin() -> str:
    return (settings.PUBLIC_API_URL or "").strip().rstrip("/")


def dashboard_url(path: str = "/dashboard") -> str:
    clean = path if path.startswith("/") else f"/{path}"
    origin = app_origin()
    return f"{origin}{clean}" if origin else clean


def api_url(path: str) -> str:
    clean = path if path.startswith("/") else f"/{path}"
    origin = api_origin()
    return f"{origin}{clean}" if origin else clean


def dashboard_links() -> dict[str, str]:
    return {
        "dashboard": dashboard_url("/dashboard"),
        "analytics": dashboard_url("/dashboard/analytics"),
        "benchmark": dashboard_url("/dashboard/benchmark"),
        "locations": dashboard_url("/dashboard/locations"),
        "reviews": dashboard_url("/dashboard/reviews"),
        "guard": dashboard_url("/dashboard/guard"),
        "reports": dashboard_url("/dashboard/reports"),
        "inbox": dashboard_url("/dashboard/inbox"),
        "tickets": dashboard_url("/dashboard/tickets"),
        "local_rank": dashboard_url("/dashboard/local-rank"),
        "approvals": dashboard_url("/dashboard/approvals"),
        "settings_connections": dashboard_url(
            "/dashboard/settings#mcp-connections"
        ),
        "mcp_docs": api_url("/api/v1/mcp/docs"),
        "llms_txt": api_url("/llms.txt"),
    }
