"""E2E checks for Ask Sayvors (the in-dashboard assistant)."""
from __future__ import annotations

import time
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


def _check_ask_sayvors_chat(
    browser,
    web_url: str,
    fixtures: dict,
    artifacts_dir: Path,
) -> None:
    """Ask Sayvors answers from the real seeded data, over the API and the UI.

    This spends a small amount of LLM credit on purpose: the check proves the
    whole LLM path works (model resolution, snapshot grounding, the streamed
    UI answer), not just that the route exists.
    """
    context = _new_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors: list[str] = []
    bad_responses: list[str] = []
    _attach_error_collectors(page, errors, allowed_console=WEB_LOGIN_CONSOLE_ALLOWED)
    page.on(
        "response",
        lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}")
        if r.status >= 400 and r.status != 401
        else None,
    )
    try:
        _login_web(
            page,
            web_url.rstrip("/"),
            fixtures["user_email"],
            fixtures["user_password"],
            r"/dashboard",
        )
        _dismiss_first_visit_tour(page)

        # 1) API answer grounded in the fixture: the tenant has exactly two
        # seeded reviews with an average rating of 3.5.
        started = time.time()
        res = _browser_fetch(
            page,
            "POST",
            "/api/v1/assistant/chat",
            {"message": "How many reviews do I have?"},
        )
        if res["status"] != 200:
            raise AssertionError(f"Ask Sayvors API failed: {res}")
        data = res.get("data") or {}
        reply = (data.get("reply") or "").strip()
        model = data.get("model") or ""
        if not reply or not model:
            raise AssertionError(f"Empty assistant reply or model: {data}")
        lowered = reply.lower()
        if not ("2" in reply or "two" in lowered):
            raise AssertionError(
                f"The reply does not mention the 2 seeded reviews: {reply!r}"
            )
        if "assistant is unavailable" in lowered:
            raise AssertionError(f"Assistant returned its unavailable message: {reply!r}")
        _log(
            f"Ask Sayvors API answered with {model} in {time.time() - started:.1f}s: "
            f"{reply[:140]!r}"
        )

        # 2) UI: open the Ask Sayvors panel, send a greeting, wait for the
        # streamed answer to land in an assistant bubble.
        # The header toggle is the only button with this aria-label; the page
        # guide also has an "Ask Sayvors" text button.
        page.locator('button[aria-label="Ask Sayvors"]').click()
        message_input = page.locator('input[aria-label="Message"]')
        message_input.wait_for(state="visible", timeout=15000)
        with page.expect_response(
            lambda r: "/api/v1/assistant/chat/stream" in r.url, timeout=90000
        ) as stream_info:
            message_input.fill("Hello")
            page.locator('button[aria-label="Send message"]').click()
        if stream_info.value.status != 200:
            raise AssertionError(
                f"Assistant stream returned {stream_info.value.status}"
            )
        try:
            page.wait_for_function(
                """() => {
                    const input = document.querySelector('input[aria-label="Message"]');
                    if (!input || input.disabled) return false;
                    const bubbles = document.querySelectorAll('div[class*="max-w-[88%]"]');
                    return Array.from(bubbles).some(
                        (b) => (b.textContent || '').trim().length > 0
                    );
                }""",
                timeout=90000,
            )
        except Exception:
            state = page.evaluate(
                """() => {
                    const input = document.querySelector('input[aria-label="Message"]');
                    const bubbles = document.querySelectorAll('div[class*="max-w-[88%]"]');
                    return {
                        disabled: input ? input.disabled : null,
                        bubbles: Array.from(bubbles).map((b) => (b.textContent || '').slice(0, 200)),
                    };
                }"""
            )
            raise AssertionError(
                f"Ask Sayvors UI did not show an assistant reply: {state}"
            ) from None
        _log("Ask Sayvors UI: panel opened, greeting sent, streamed reply rendered")

        if errors:
            raise AssertionError(
                "Browser errors during Ask Sayvors chat:\n"
                + "\n".join(errors[:10])
                + (
                    "\nFailed responses:\n" + "\n".join(bad_responses[:10])
                    if bad_responses
                    else ""
                )
            )
    except Exception:
        _save_failure_screenshot(page, artifacts_dir, "ask-sayvors-chat")
        raise
    finally:
        _close_context(context)
