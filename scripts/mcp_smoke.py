#!/usr/bin/env python3
"""Smoke-check a deployed Sayvors MCP endpoint.

Checks public discovery/docs, OAuth metadata, the unauthenticated 401 gate, and
(optionally with a bearer token) initialize, tools/list, prompts/list,
resources/list, resource template resolution and a couple of resource reads.
It is read-only and prints no token values.

Usage:
    python scripts/mcp_smoke.py --base-url https://api.sayvors.com \
        --token "$SAYVORS_MCP_TOKEN"
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_TIMEOUT = 15.0
DEFAULT_BASE = "http://127.0.0.1:8000"
EXPECTED_PROMPTS = {
    "weekly_business_review",
    "visibility_audit",
    "review_triage",
    "inbox_triage",
    "gbp_update_plan",
    "complaint_escalation",
    "content_calendar",
    "guard_restore_plan",
    "monthly_owner_report",
}
EXPECTED_RESOURCES = {
    "sayvors://facts",
    "sayvors://locations",
    "sayvors://today-brief",
    "sayvors://approvals",
    "sayvors://rank-grid/latest",
    "sayvors://guard/changes",
    "sayvors://links",
    "sayvors://skills",
    "ui://sayvors/today-brief.html",
    "ui://sayvors/rank-grid.html",
    "ui://sayvors/review-sentiment.html",
    "ui://sayvors/report-snapshot.html",
}


class Report:
    def __init__(self) -> None:
        self.failed = 0
        self.passed = 0

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        if ok:
            self.passed += 1
            print(f"[PASS] {label}" + (f" - {detail}" if detail else ""))
        else:
            self.failed += 1
            print(f"[FAIL] {label}" + (f" - {detail}" if detail else ""))
        return ok

    def skip(self, label: str, detail: str = "") -> None:
        print(f"[SKIP] {label}" + (f" - {detail}" if detail else ""))


def _request(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    token: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[int, dict[str, str], str]:
    headers = {"Accept": "application/json, text/event-stream"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (
                int(resp.status),
                {k.lower(): v for k, v in resp.headers.items()},
                resp.read().decode("utf-8", "replace"),
            )
    except urllib.error.HTTPError as exc:
        return (
            int(exc.code),
            {k.lower(): v for k, v in (exc.headers or {}).items()},
            exc.read().decode("utf-8", "replace"),
        )


def _parse_rpc(content_type: str, raw: str) -> dict[str, Any] | None:
    """Parse a JSON-RPC response body, tolerating SSE framing."""
    try:
        if "text/event-stream" in (content_type or "").lower():
            payloads = [
                line[5:].strip()
                for line in raw.splitlines()
                if line.startswith("data:")
            ]
            if not payloads:
                return None
            return json.loads(payloads[-1])
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        return None


def _initialize_params() -> dict[str, Any]:
    """Spec-compliant initialize params; the MCP SDK rejects an empty object."""
    try:
        from mcp import types

        version = types.LATEST_PROTOCOL_VERSION
    except Exception:
        version = "2026-07-28"
    return {
        "protocolVersion": version,
        "capabilities": {},
        "clientInfo": {"name": "sayvors-mcp-smoke", "version": "1.0"},
    }


def _rpc(
    base: str,
    token: str | None,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    req_id: int = 1,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[int, dict[str, str], dict[str, Any] | None, str]:
    if method == "initialize" and params is None:
        params = _initialize_params()
    status, headers, raw = _request(
        f"{base}/api/v1/mcp",
        method="POST",
        body={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        },
        token=token,
        timeout=timeout,
    )
    return status, headers, _parse_rpc(headers.get("content-type", ""), raw), raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("SAYVORS_MCP_BASE") or DEFAULT_BASE,
        help="Public API origin (default: env SAYVORS_MCP_BASE or localhost:8000)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("SAYVORS_MCP_TOKEN", ""),
        help="Personal MCP bearer token (default: env SAYVORS_MCP_TOKEN)",
    )
    parser.add_argument(
        "--require-token",
        action="store_true",
        help="Fail instead of skipping authenticated checks when no token is given",
    )
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="Per-request timeout seconds"
    )
    args = parser.parse_args(argv)
    base = args.base_url.strip().rstrip("/")
    token = args.token.strip()
    report = Report()
    print(f"Sayvors MCP smoke check: {base}")

    # 1. Public discovery and docs.
    status, _, text = _request(f"{base}/llms.txt", timeout=args.timeout)
    report.check(
        status == 200 and "/api/v1/mcp" in text and "sayvors:read" in text,
        "GET /llms.txt",
        f"status={status} bytes={len(text)}",
    )
    status, _, html = _request(f"{base}/api/v1/mcp/docs", timeout=args.timeout)
    report.check(
        status == 200
        and "sayvors_guard_status" in html
        and "Prompts, resources and skills" in html,
        "GET /api/v1/mcp/docs",
        f"status={status} bytes={len(html)}",
    )
    status, _, raw = _request(
        f"{base}/.well-known/oauth-protected-resource/api/v1/mcp",
        timeout=args.timeout,
    )
    try:
        meta = json.loads(raw)
    except ValueError:
        meta = {}
    report.check(
        status == 200 and str(meta.get("resource") or "").rstrip("/") == f"{base}/api/v1/mcp",
        "OAuth protected resource metadata",
        f"status={status} resource={meta.get('resource')}",
    )
    status, _, raw = _request(
        f"{base}/.well-known/oauth-authorization-server",
        timeout=args.timeout,
    )
    try:
        auth_meta = json.loads(raw)
    except ValueError:
        auth_meta = {}
    report.check(
        status == 200
        and bool(auth_meta.get("authorization_endpoint"))
        and bool(auth_meta.get("token_endpoint")),
        "OAuth authorization server metadata",
        f"status={status}",
    )

    # 2. Unauthenticated requests must fail closed with WWW-Authenticate.
    status, headers, payload, raw = _rpc(
        base, None, "initialize", {}, timeout=args.timeout
    )
    report.check(
        status == 401 and "resource_metadata=" in headers.get("www-authenticate", ""),
        "Unauthenticated MCP initialize returns 401 + resource_metadata",
        f"status={status}",
    )

    if not token:
        if args.require_token:
            report.check(False, "Authenticated MCP checks", "no token supplied")
        else:
            report.skip(
                "Authenticated MCP checks",
                "pass --token or set SAYVORS_MCP_TOKEN",
            )
        print(f"\nSummary: {report.passed} passed, {report.failed} failed")
        return 1 if report.failed else 0

    # 3. Authenticated protocol smoke.
    status, _, rpc, raw = _rpc(
        base, token, "initialize", {}, req_id=1, timeout=args.timeout
    )
    result = (rpc or {}).get("result") or {}
    report.check(
        status == 200 and isinstance(result, dict) and bool(result.get("serverInfo")),
        "Authenticated MCP initialize",
        f"status={status} server={((result.get('serverInfo') or {}).get('name'))}",
    )

    status, _, rpc, raw = _rpc(
        base, token, "tools/list", {}, req_id=2, timeout=args.timeout
    )
    tools = ((rpc or {}).get("result") or {}).get("tools") or []
    report.check(
        status == 200 and len(tools) >= 100,
        "tools/list",
        f"status={status} count={len(tools)}",
    )

    status, _, rpc, raw = _rpc(
        base, token, "prompts/list", {}, req_id=3, timeout=args.timeout
    )
    prompts = ((rpc or {}).get("result") or {}).get("prompts") or []
    prompt_names = {p.get("name") for p in prompts if isinstance(p, dict)}
    report.check(
        status == 200 and EXPECTED_PROMPTS <= prompt_names,
        "prompts/list",
        f"status={status} count={len(prompt_names)}",
    )

    status, _, rpc, raw = _rpc(
        base, token, "resources/list", {}, req_id=4, timeout=args.timeout
    )
    resources = ((rpc or {}).get("result") or {}).get("resources") or []
    resource_uris = {str(r.get("uri")) for r in resources if isinstance(r, dict)}
    report.check(
        status == 200 and EXPECTED_RESOURCES <= resource_uris,
        "resources/list",
        f"status={status} count={len(resource_uris)}",
    )

    status, _, rpc, raw = _rpc(
        base, token, "resources/templates/list", {}, req_id=5, timeout=args.timeout
    )
    templates = ((rpc or {}).get("result") or {}).get("resourceTemplates") or []
    template_uris = {str(t.get("uriTemplate")) for t in templates if isinstance(t, dict)}
    report.check(
        status == 200 and any("sayvors://skills/" in uri for uri in template_uris),
        "resources/templates/list",
        f"status={status} templates={sorted(template_uris)[:3]}",
    )

    status, _, rpc, raw = _rpc(
        base,
        token,
        "resources/read",
        {"uri": "sayvors://links"},
        req_id=6,
        timeout=args.timeout,
    )
    contents = ((rpc or {}).get("result") or {}).get("contents") or []
    link_text = ""
    if contents and isinstance(contents[0], dict):
        link_text = str(contents[0].get("text") or "")
    try:
        link_data = json.loads(link_text)
    except ValueError:
        link_data = {}
    report.check(
        status == 200
        and isinstance(link_data, dict)
        and "dashboard" in link_data
        and "approvals" in link_data,
        "resources/read sayvors://links",
        f"status={status} keys={len(link_data) if isinstance(link_data, dict) else 0}",
    )

    status, _, rpc, raw = _rpc(
        base,
        token,
        "resources/read",
        {"uri": "ui://sayvors/today-brief.html"},
        req_id=7,
        timeout=args.timeout,
    )
    contents = ((rpc or {}).get("result") or {}).get("contents") or []
    widget_item = contents[0] if contents and isinstance(contents[0], dict) else {}
    widget_html = str(widget_item.get("text") or "")
    report.check(
        status == 200
        and widget_item.get("mimeType") == "text/html;profile=mcp-app"
        and "SayvorsWidget" in widget_html,
        "resources/read widget ui://sayvors/today-brief.html",
        f"status={status} mime={widget_item.get('mimeType')} bytes={len(widget_html)}",
    )

    status, _, rpc, raw = _rpc(
        base,
        token,
        "resources/read",
        {"uri": "sayvors://skills/weekly_business_review"},
        req_id=8,
        timeout=args.timeout,
    )
    contents = ((rpc or {}).get("result") or {}).get("contents") or []
    skill_text = ""
    if contents and isinstance(contents[0], dict):
        skill_text = str(contents[0].get("text") or "")
    report.check(
        status == 200
        and "Weekly business review" in skill_text
        and "sayvors_business_overview" in skill_text,
        "resources/read skill template",
        f"status={status} bytes={len(skill_text)}",
    )

    status, _, rpc, raw = _rpc(
        base,
        token,
        "prompts/get",
        {"name": "weekly_business_review", "arguments": {}},
        req_id=9,
        timeout=args.timeout,
    )
    messages = ((rpc or {}).get("result") or {}).get("messages") or []
    prompt_text = ""
    if messages and isinstance(messages[-1], dict):
        content = messages[-1].get("content")
        if isinstance(content, dict):
            prompt_text = str(content.get("text") or "")
    report.check(
        status == 200 and "sayvors_business_overview" in prompt_text,
        "prompts/get weekly_business_review",
        f"status={status} bytes={len(prompt_text)}",
    )

    print(f"\nSummary: {report.passed} passed, {report.failed} failed")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
