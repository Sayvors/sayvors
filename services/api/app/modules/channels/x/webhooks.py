"""X webhook security: CRC handshake and HMAC-SHA256 signatures.

Both are keyed with the app's OAuth 2.0 client secret (X_CLIENT_SECRET), never
with the bearer token or a user token.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re

# X's CRC tokens are exactly 48 URL-safe Base64 characters. Anything else is
# not a CRC request and must never be signed.
CRC_TOKEN = re.compile(r"[A-Za-z0-9_-]{48}")


def _sign(secret: str, message: bytes) -> str:
    digest = hmac.new(secret.encode(), message, hashlib.sha256).digest()
    return "sha256=" + base64.b64encode(digest).decode()


def verify_signature(secret: str, raw_body: bytes, header: str | None) -> bool:
    """Constant-time check of X's signature over the raw body bytes."""
    if not header:
        return False
    return hmac.compare_digest(_sign(secret, raw_body), header)


def crc_response(
    secret: str, crc_token: str, nonce: str, signature: str | None
) -> dict | None:
    """The CRC JSON body, or None when the request must be rejected (400).

    The request signature covers ``crc_token=...&nonce=...``; the response
    token covers the ``crc_token`` alone. Validating first stops this endpoint
    from being an oracle that signs attacker-chosen data.
    """
    if not crc_token or not CRC_TOKEN.fullmatch(crc_token):
        return None
    if not verify_signature(
        secret, f"crc_token={crc_token}&nonce={nonce}".encode(), signature
    ):
        return None
    return {"response_token": _sign(secret, crc_token.encode())}
