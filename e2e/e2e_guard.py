"""E2E checks for guard."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from .core import (
    WEB_LOGIN_CONSOLE_ALLOWED,
    _attach_error_collectors,
    _browser_fetch,
    _close_context,
    _dismiss_first_visit_tour,
    _login_web,
    _log,
    _new_context,
    _save_failure_screenshot,
)


async def _set_channel_access_token(
    env: dict, channel_id: str, raw: str | None
) -> None:
    """Temporarily mark the channel as Google-connected (restore needs it).

    Cleared again right after the restore request so background sync workers
    never see a fake token.
    """
    from app.modules.channels.service import encrypt_token

    Channel = env["Channel"]
    async with env["async_session"]() as db:
        row = await db.get(Channel, channel_id)
        if row is None:
            raise AssertionError("Guard fixture channel disappeared")
        row.access_token = encrypt_token(raw) if raw else None
        await db.commit()


async def _guard_change_flags(env: dict, change_id: str) -> dict:
    GuardChange = env["GuardChange"]
    async with env["async_session"]() as db:
        row = await db.get(GuardChange, change_id)
        if row is None:
            return {}
        return {
            "acknowledged_at": row.acknowledged_at,
            "restore_request_id": row.restore_request_id,
        }


def _check_guard_changes(
    browser,
    web_url: str,
    runtime: dict,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Seeded Guard change -> acknowledge -> idempotent restore request.

    The restore is an approval request (never a direct Google call), so this
    is fully local. The mode toggle is round-tripped and restored.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    channel = fixtures["google_channel_id"]
    change_id = fixtures["guard_change_id"]
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) The seeded change is listed with its before/after values.
        changes = _browser_fetch(
            page, "GET", f"/api/v1/guard/changes?channel_id={channel}&limit=50"
        )
        items = (changes.get("data") or {}).get("items") or []
        row = next((item for item in items if item.get("id") == change_id), None)
        if changes["status"] != 200 or row is None:
            raise AssertionError(f"Seeded Guard change missing from the list: {changes}")
        if row.get("old_value") != "E2E Old Name" or row.get("new_value") != "E2E New Name":
            raise AssertionError(f"Guard change values were not preserved: {row}")
        if not row.get("restorable"):
            raise AssertionError(
                f"Seeded change is not restorable (field allowlist?): {row}"
            )

        # 2) Acknowledge persists.
        ack = _browser_fetch(
            page,
            "POST",
            "/api/v1/guard/changes/acknowledge",
            {"change_ids": [change_id]},
        )
        if ack["status"] != 200 or (ack.get("data") or {}).get("acknowledged") != 1:
            raise AssertionError(f"Acknowledge failed: {ack}")
        flags = runtime["run"](_guard_change_flags(runtime["env"], change_id))
        if flags.get("acknowledged_at") is None:
            raise AssertionError("Acknowledged change was not persisted")

        # 3) Restore creates one approval request; replaying the same
        # idempotency key returns the same request instead of a duplicate.
        key = f"e2e-restore-{uuid.uuid4().hex[:10]}"
        # The restore request requires a connected Google account (it is a
        # request only - no Google call happens here). Mark the channel
        # connected for this one call and clear it immediately after.
        runtime["run"](
            _set_channel_access_token(runtime["env"], channel, "e2e-fake-access")
        )
        try:
            restore = _browser_fetch(
                page,
                "POST",
                "/api/v1/guard/restore",
                {"change_ids": [change_id], "idempotency_key": key},
            )
            data = restore.get("data") or {}
            request_id = data.get("request_id") or ""
            if (
                restore["status"] != 200
                or not request_id
                or data.get("created") is not True
            ):
                raise AssertionError(f"Restore request failed: {restore}")
            again = _browser_fetch(
                page,
                "POST",
                "/api/v1/guard/restore",
                {"change_ids": [change_id], "idempotency_key": key},
            )
            again_data = again.get("data") or {}
            if (
                again["status"] != 200
                or again_data.get("request_id") != request_id
                or again_data.get("created") is not False
            ):
                raise AssertionError(f"Restore is not idempotent: {again}")
        finally:
            runtime["run"](
                _set_channel_access_token(runtime["env"], channel, None)
            )
        # The change row is linked to the request only when the restore is
        # executed; at request time the approval queue is the source of truth.
        approvals = _browser_fetch(
            page, "GET", "/api/v1/mcp/approvals?kind=guard_restore&limit=50"
        )
        items = (approvals.get("data") or {}).get("items") or []
        approval = next((a for a in items if a.get("id") == request_id), None)
        if (
            approvals["status"] != 200
            or approval is None
            or approval.get("status") != "pending"
        ):
            raise AssertionError(
                f"Restore approval was not queued as pending: {approvals}"
            )

        # 4) Mode toggle round-trips and is restored.
        mode = _browser_fetch(page, "GET", "/api/v1/guard/mode")
        current = (mode.get("data") or {}).get("enabled")
        if mode["status"] != 200 or current is None:
            raise AssertionError(f"Guard mode read failed: {mode}")
        patched = _browser_fetch(
            page, "PATCH", "/api/v1/guard/mode", {"enabled": not current}
        )
        if patched["status"] != 200 or (patched.get("data") or {}).get(
            "enabled"
        ) is not (not current):
            raise AssertionError(f"Guard mode toggle failed: {patched}")
        _browser_fetch(page, "PATCH", "/api/v1/guard/mode", {"enabled": current})
        _log(
            f"Guard change {change_id}: listed, acknowledged, restore request "
            f"{request_id} idempotent, mode round-tripped"
        )

        if errors:
            raise AssertionError(
                "Browser errors during Guard changes:\n" + "\n".join(errors[:10])
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "guard-changes")
        raise
    finally:
        _close_context(context)
