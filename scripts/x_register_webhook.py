"""Register (or manage) the X webhook this deployment receives events on.

X delivers Activity API events to ONE app-wide webhook, registered with an
OAuth 2.0 App Only Bearer Token. The token comes from ``X_BEARER_TOKEN`` when
set, otherwise from the same ``X_CLIENT_ID`` / ``X_CLIENT_SECRET`` the API uses
(client-credentials grant) - no extra secret to keep.

The URL must be public HTTPS with no port, and the API must be running:
registering makes X perform its CRC check against the URL, which our webhook
endpoint answers with the client-secret HMAC. Afterwards put the printed id in
``X_WEBHOOK_ID`` so connect can create Activity subscriptions.

Usage (from ``services/api`` with the deployment's env):

    python ../../scripts/x_register_webhook.py             # register X_WEBHOOK_URL
    python ../../scripts/x_register_webhook.py --list
    python ../../scripts/x_register_webhook.py --validate 1234
    python ../../scripts/x_register_webhook.py --delete 1234
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

import httpx

API = "https://api.x.com/2"
APP_TOKEN_URL = "https://api.x.com/oauth2/token"


async def _app_bearer(http: httpx.AsyncClient) -> str:
    from app.config import settings

    env_token = (os.environ.get("X_BEARER_TOKEN") or "").strip()
    if env_token:
        return env_token
    if not settings.X_CLIENT_ID or not settings.X_CLIENT_SECRET:
        raise SystemExit(
            "Set X_BEARER_TOKEN, or X_CLIENT_ID / X_CLIENT_SECRET, first."
        )
    resp = await http.post(
        APP_TOKEN_URL,
        data={"grant_type": "client_credentials"},
        auth=(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET),
    )
    if resp.status_code >= 400:
        raise SystemExit(
            f"Could not obtain an app bearer token ({resp.status_code}): "
            f"{resp.text[:300]}"
        )
    return str(resp.json().get("access_token") or "")


def _check_url(url: str) -> str:
    if not url.startswith("https://"):
        raise SystemExit(f"X requires an https URL, got: {url!r}")
    host_part = url.split("://", 1)[1].split("/", 1)[0]
    if ":" in host_part:
        raise SystemExit(f"X rejects a URL with a port: {url!r}")
    if "localhost" in host_part or host_part.startswith("127."):
        raise SystemExit(
            "X must reach the URL itself - localhost will never pass the CRC "
            "check. Use the public API origin (or a tunnel while testing)."
        )
    return url.rstrip("/")


async def _main(args: argparse.Namespace) -> int:
    from app.config import settings

    async with httpx.AsyncClient(timeout=30) as http:
        bearer = await _app_bearer(http)
        headers = {"Authorization": f"Bearer {bearer}"}

        if args.list:
            resp = await http.get(f"{API}/webhooks", headers=headers)
            print(resp.status_code, resp.text[:2000])
            return 0 if resp.status_code < 400 else 1

        if args.delete:
            resp = await http.delete(f"{API}/webhooks/{args.delete}", headers=headers)
            print(resp.status_code, resp.text[:2000])
            print("Remove that id from X_WEBHOOK_ID if it was the registered one.")
            return 0 if resp.status_code < 400 else 1

        if args.validate:
            resp = await http.put(f"{API}/webhooks/{args.validate}", headers=headers)
            print(resp.status_code, resp.text[:2000])
            return 0 if resp.status_code < 400 else 1

        url = _check_url(args.url or settings.X_WEBHOOK_URL)
        existing = await http.get(f"{API}/webhooks", headers=headers)
        webhook_id = ""
        if existing.status_code < 400:
            for row in (existing.json().get("data") or []):
                if str(row.get("url") or "").rstrip("/") == url:
                    webhook_id = str(row.get("id") or "")
                    print(f"Webhook already registered for this URL: {webhook_id}")
                    break

        if not webhook_id:
            resp = await http.post(f"{API}/webhooks", headers=headers, json={"url": url})
            if resp.status_code >= 400:
                print(resp.status_code, resp.text[:2000])
                print(
                    "Registration failed. The most common cause is a failed CRC: "
                    "the API must be reachable at this URL right now and answer "
                    "GET with crc_token + a valid X-Twitter-Webhooks-Signature-OAuth2."
                )
                return 1
            webhook_id = str((resp.json().get("data") or {}).get("id") or "")
            print(f"Registered webhook {webhook_id} for {url}")

        # Re-run the CRC now: a webhook can be registered but marked invalid.
        check = await http.put(f"{API}/webhooks/{webhook_id}", headers=headers)
        print("CRC re-validation:", check.status_code, check.text[:500])

    print()
    print(f"Next: set X_WEBHOOK_ID={webhook_id} in the API environment, then")
    print("restart the API and reconnect X so subscriptions are created.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", help="Webhook URL (default: X_WEBHOOK_URL)")
    parser.add_argument("--list", action="store_true", help="List registered webhooks")
    parser.add_argument("--validate", metavar="ID", help="Re-run the CRC for a webhook")
    parser.add_argument("--delete", metavar="ID", help="Delete a webhook")
    return asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
