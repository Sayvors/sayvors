# X (Twitter) Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Connect a tenant's X account, ingest DMs and mentions, answer them with the Sayvors assistant, publish Posts with media, and show the account profile.

**Architecture:** A new `services/api/app/modules/channels/x/` module mirrors the Meta module: OAuth 2.0 PKCE for connect, encrypted token storage on the existing `Channel` row (`platform="x"` already exists in the enum), a webhook ingress that verifies X's CRC/signature and writes raw events through the transactional outbox, a worker that normalises events into the existing message/contact tables, and a publish adapter. X Activity API subscriptions provide real-time DMs, mentions and replies; `GET /2/dm_events` is the backfill/polling fallback. Every entry point is gated by `X_CONNECT_ENABLED` (added in `6164204e`).

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Redis, httpx, Kafka/outbox workers, Next.js (web), pytest/pytest-asyncio, Vitest.

**Research date:** 2026-12-07 against `docs.x.com` (X API v2 OpenAPI `2.175`). X changes its API; re-check the linked page before coding each phase.

## Phase map

Each phase produces working, testable software and can ship alone.

| Phase | Delivers | Plan tasks |
| - | - | - |
| 0 | OAuth connect, Channel row, profile sync, web UI | Tasks 1–6 |
| 1 | Webhook ingress (CRC/signature), XAA subscriptions, DM ingestion, polling fallback | Tasks 7–13 |
| 2 | AI auto-replies and human outbound DMs with rate-limit handling | Tasks 14–18 |
| 3 | Mentions and reply-thread handling | Tasks 19–22 |
| 4 | Publishing Posts with media and scheduler integration | Tasks 23–28 |
| 5 | Profile display, analytics, and the read-only profile limitation | Tasks 27–30 |
| 6 | X Chat (encrypted DMs) decision gate | Task 31 |

## Verified X API surface (from docs.x.com)

| Capability | Endpoint(s) | Scope / auth | Notes |
| - | - | - | - |
| OAuth 2.0 PKCE | `https://x.com/i/oauth2/authorize`, `POST https://api.x.com/2/oauth2/token` | client id/secret | Access token ~2 h; refresh token only with `offline.access`. OAuth 1.0a retires 2027-01-31. |
| Read own account | `GET /2/users/me` | `users.read` | 75 req/15 min per user. |
| Read DMs | `GET /2/dm_events`, `/2/dm_conversations/with/:participant_id/dm_events`, `/2/dm_conversations/:dm_conversation_id/dm_events`, `GET /2/dm_events/:id` | `dm.read`, `tweet.read`, `users.read` | 15 req/15 min per user. 30-day retention. |
| Send / delete DMs | `POST /2/dm_conversations/with/:participant_id/messages`, `POST /2/dm_conversations/:dm_conversation_id/messages`, `POST /2/dm_conversations` (group), `DELETE /2/dm_events/:id` | `dm.write` (+ `dm.read` for some expansions) | 15 req/15 min and 1,440/24 h per user; 1,440/24 h per app. |
| DM events | `dm.received`, `dm.sent`, `dm.read`, `dm.indicate_typing` | user context | Legacy, **unencrypted** DMs. Shape: `payload.direct_message_events[]` + `payload.users` map. |
| Encrypted X Chat | `chat.received`, `chat.sent`, Chat API + encryption SDK | user context | Separate stack; not covered by `dm.*` events. Phase 6. |
| Read Posts / mentions | `GET /2/users/:id/mentions`, `GET /2/tweets/:id`, timelines | `tweet.read` | Mentions 300 req/15 min per user. |
| Create / delete Post | `POST /2/tweets`, `DELETE /2/tweets/:id` | `tweet.read tweet.write users.read` | 100 req/15 min per user; quote-posting is Enterprise-only. |
| Media | `POST /2/media/upload` (images), `POST /2/media/upload/initialize`, `/:id/append`, `/:id/finalize`, `GET /2/media/upload` | `media.write` | 500 uploads/15 min per user. |
| Webhooks | `POST/GET /2/webhooks`, `PUT/DELETE /2/webhooks/:id`, `POST /2/webhooks/replay` | app bearer token | HTTPS, public, no port, 10 s response. CRC + HMAC-SHA256 signature with the OAuth 2.0 client secret. |
| Activity subscriptions | `POST/GET /2/activity/subscriptions`, `PUT/DELETE /2/activity/subscriptions/:id`, `GET /2/activity/stream` | app bearer for public events; user context for private events | Self-serve cap: 1,500 subscriptions. |
| Update profile | **none in X API v2** | — | `GET /2/users/me` only; profile writes were v1.1 (OAuth 1.0a). Display + deep link, never a fake editor. |

Source pages: `docs.x.com/x-api/direct-messages/manage/introduction`, `.../lookup/introduction`, `docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code`, `docs.x.com/x-api/webhooks/introduction`, `docs.x.com/x-api/activity/introduction`, `docs.x.com/x-api/activity/event-payloads`, `docs.x.com/x-api/media/upload-media`, `docs.x.com/x-api/posts/create-post`, `docs.x.com/x-api/getting-started/pricing`, `docs.x.com/x-api/fundamentals/rate-limits`. Repo notes: `docs/integrations/api-profile-banner-support.md`, `docs/api/webhooks.md`, `docs/security/authorization.md`.

## Hard constraints and decisions

- **The X API is paid, per use.** DM event read `$0.010`, DM create `$0.015`, Post create `$0.015` (`$0.200` when the text contains a URL), media metadata `$0.005`, `dm.received` webhook event `$0.010` each. Add a per-tenant daily budget guard before enabling production.
- **Rate limits are the design driver.** DM read and send are 15 requests per 15 minutes per user. Webhooks are the primary ingress; polling is a bounded fallback, never the main path.
- **X Chat is a different messaging stack.** `dm.received` only covers unencrypted DMs. Do not claim full DM coverage until Phase 6 ships or the production account's traffic is measured as legacy-only.
- **Profile is read-only.** X API v2 has no profile-update endpoint. The UI shows the synced profile and links to `x.com/settings/profile`; it must not present an editable form.
- **Webhooks are app-wide, subscriptions are per user.** One webhook URL per app; one subscription per event type per connected X account. Store both ids and reconcile on connect/disconnect.
- **Private events need user-context auth.** Create `dm.received`, `post.mention.create` and `post.reply.create` subscriptions with the channel's user token, not the app bearer.
- **Reuse the existing patterns.** Outbox → Kafka topic (`meta-events` is the model), `Channel` for credentials, `ChannelMessage` for conversation history, the shared reply-context layer, and the publish adapter registry.
- **Flag it everywhere.** `X_CONNECT_ENABLED` (API) and `NEXT_PUBLIC_X_CONNECT_ENABLED` (web) gate connect UI and endpoints; existing channels keep working when false.
- **Tenant scope is never an argument.** Every router derives the tenant from the authenticated context, like `meta/router.py`.

## File structure map

Backend (create unless noted):

```text
services/api/app/modules/channels/x/
  __init__.py
  client.py          # httpx client: base URL, auth, 429 backoff, endpoint methods
  oauth.py           # PKCE, authorize URL, token exchange, refresh
  service.py         # connect/disconnect, Channel persistence, subscriptions
  router.py          # /api/v1/channels/x/connect, /callback, /status
  webhooks.py        # CRC + signature verification (pure functions)
  webhook_router.py  # GET/POST /api/v1/channels/x/webhooks
  normalizer.py      # XAA envelope -> internal inbound event
  activity.py        # XAA subscription CRUD (create on connect, delete on disconnect)
  events_worker.py   # consumes the "x-events" topic
  poll_worker.py     # GET /2/dm_events backfill fallback
  consumer.py        # X inbound -> shared reply generation -> outbound DM
  publish.py         # publish adapter (Post + media)
```

Modify:

```text
services/api/app/config.py                                  # X_CLIENT_*, X_WEBHOOK_*, X_REDIRECT_URI
services/api/app/modules/channels/models.py                 # XWebhookEvent, XActivitySubscription
services/api/app/modules/channels/router.py                 # mount the X routers
services/api/app/modules/channels/publish/service.py        # register the X adapter
services/api/app/modules/kafka/topics.py                    # add ("x-events", 12, 1)
services/api/app/workers/main.py                            # register x-events worker and poll loop
services/api/app/modules/admin/router.py                    # show X flags/config
services/api/alembic/versions/                              # one migration for the new X tables
```

Tests (create):

```text
services/api/tests/test_x_oauth.py
services/api/tests/test_x_webhooks.py
services/api/tests/test_x_activity.py
services/api/tests/test_x_normalizer.py
services/api/tests/test_x_consumer.py
services/api/tests/test_x_publish.py
```

Web (create unless noted):

```text
apps/web/components/channels/connect/XConnectFlow.tsx
apps/web/app/dashboard/channels/x/page.tsx
apps/web/app/dashboard/channels/x/connect/page.tsx
apps/web/components/channels/x/XHub.tsx
apps/web/components/channels/x/DmTab.tsx
apps/web/components/channels/x/MentionsTab.tsx
apps/web/components/channels/x/PostComposer.tsx
apps/web/components/channels/PlatformMark.tsx                # add the X mark (modify)
apps/web/lib/channel-data.ts                               # X entry reflects the flag (modify)
```

Docs (create/modify): `docs/api/configuration.md` (env table), `docs/security/x-integration.md` (new: token, webhook and budget invariants), `docs/api/webhooks.md` (X section: replace the legacy AAA notes with the v2 flow).

## Environment

Add to `services/api/.env.example` and `deploy/env.prod.example`:

```dotenv
# X (Twitter) integration. X_CONNECT_ENABLED already gates the UI/endpoints.
X_CLIENT_ID=
X_CLIENT_SECRET=
X_REDIRECT_URI=http://localhost:8000/api/v1/channels/x/callback
# App-wide webhook registered with POST /2/webhooks (one per app).
X_WEBHOOK_ID=
# Optional: override the public webhook URL used when registering it.
X_WEBHOOK_URL=https://api.sayvors.com/api/v1/channels/x/webhooks
# Daily per-tenant spend ceiling in USD; 0 disables the guard (dev only).
X_DAILY_BUDGET_USD=5
```

And to `apps/web/.env.example`:

```dotenv
NEXT_PUBLIC_X_CONNECT_ENABLED=false
```

Local development (already set in this working copy): `X_CONNECT_ENABLED=true` and
`NEXT_PUBLIC_X_CONNECT_ENABLED=true`. Staging/production keep both false until
the developer account and paid tier are approved.

---

## Phase 0: Connect an X account

### Task 1: Settings and the X platform constant

**Files:**
- Modify: `services/api/app/config.py` (next to the Meta connect flags)
- Modify: `services/api/app/modules/admin/router.py` (env status groups)
- Test: `services/api/tests/test_x_oauth.py`

- [ ] **Step 1: Add the settings**

```python
    # X (Twitter) OAuth 2.0 PKCE. X_CONNECT_ENABLED gates the connect UI and
    # endpoints; these values are only needed once a connection is attempted.
    X_CLIENT_ID: str = ""
    X_CLIENT_SECRET: str = ""
    X_REDIRECT_URI: str = "http://localhost:8000/api/v1/channels/x/callback"
    X_WEBHOOK_ID: str = ""
    X_WEBHOOK_URL: str = ""
    # Daily per-tenant ceiling in USD. 0 disables the guard (development only).
    X_DAILY_BUDGET_USD: float = 5.0
```

- [ ] **Step 2: Expose the connect flag in the admin env status**

In the existing `"X (Twitter)"` group in `admin/router.py` add:

```python
            item("X_CLIENT_ID", settings.X_CLIENT_ID),
            item("X_CLIENT_SECRET", settings.X_CLIENT_SECRET),
            item("X_WEBHOOK_ID", settings.X_WEBHOOK_ID),
```

- [ ] **Step 3: Verify**

Run: `cd services/api && python -c "from app.config import Settings; s = Settings(_env_file=None); assert s.X_CONNECT_ENABLED is False and s.X_DAILY_BUDGET_USD == 5.0; print('ok')"`
Expected: `ok`

- [ ] **Step 4: Commit**

```bash
git add services/api/app/config.py services/api/app/modules/admin/router.py
git commit -m "feat(x): add X OAuth and webhook settings"
```

### Task 2: PKCE and the authorize URL

**Files:**
- Create: `services/api/app/modules/channels/x/__init__.py`
- Create: `services/api/app/modules/channels/x/oauth.py`
- Test: `services/api/tests/test_x_oauth.py`

- [ ] **Step 1: Write the failing test**

```python
import base64
import hashlib
from urllib.parse import parse_qs, urlparse

from app.modules.channels.x import oauth


def _expected_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def test_pkce_pair_is_s256():
    verifier, challenge = oauth.pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == _expected_challenge(verifier)


def test_authorize_url_carries_every_required_parameter(monkeypatch):
    monkeypatch.setattr(oauth.settings, "X_CLIENT_ID", "client-1")
    monkeypatch.setattr(oauth.settings, "X_REDIRECT_URI", "http://localhost:8000/cb")

    params = parse_qs(urlparse(oauth.authorize_url("state-1", "challenge-1")).query)

    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["client-1"]
    assert params["redirect_uri"] == ["http://localhost:8000/cb"]
    assert params["code_challenge"] == ["challenge-1"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == ["state-1"]
    assert params["scope"][0].split() == list(oauth.SCOPES)
```

- [ ] **Step 2: Run it and watch it fail**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: FAIL with `ModuleNotFoundError: app.modules.channels.x`.

- [ ] **Step 3: Write the minimal implementation**

```python
"""OAuth 2.0 Authorization Code with PKCE for X.

X issues a two-hour access token; only the ``offline.access`` scope adds a
refresh token, which is why it is always requested.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import urlencode

from ....config import settings

AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"

# Everything the integration uses. Asking for less means a later feature
# silently 403s; asking for more makes the consent screen scarier than needed.
SCOPES = (
    "tweet.read",
    "tweet.write",
    "users.read",
    "dm.read",
    "dm.write",
    "media.write",
    "offline.access",
)


def pkce_pair() -> tuple[str, str]:
    """A verifier and its S256 challenge (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorize_url(state: str, challenge: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": settings.X_CLIENT_ID,
        "redirect_uri": settings.X_REDIRECT_URI,
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
```

- [ ] **Step 4: Run it and watch it pass**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x services/api/tests/test_x_oauth.py
git commit -m "feat(x): PKCE pair and authorize URL"
```

### Task 3: Token exchange and refresh

**Files:**
- Modify: `services/api/app/modules/channels/x/oauth.py`
- Test: `services/api/tests/test_x_oauth.py`

- [ ] **Step 1: Write the failing test**

```python
import pytest


class _FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeClient:
    last: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *, data, auth):
        type(self).last = {"url": url, "data": data, "auth": auth}
        return _FakeResponse({
            "token_type": "bearer", "access_token": "at", "refresh_token": "rt",
            "expires_in": 7200, "scope": "dm.read dm.write",
        })


@pytest.mark.asyncio
async def test_exchange_code_posts_the_verifier_and_returns_tokens(monkeypatch):
    monkeypatch.setattr(oauth.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(oauth.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(oauth.settings, "X_CLIENT_SECRET", "csecret")
    monkeypatch.setattr(oauth.settings, "X_REDIRECT_URI", "http://localhost:8000/cb")

    tokens = await oauth.exchange_code("code-1", "verifier-1")

    assert tokens["access_token"] == "at"
    sent = _FakeClient.last
    assert sent["url"] == oauth.TOKEN_URL
    assert sent["data"]["grant_type"] == "authorization_code"
    assert sent["data"]["code_verifier"] == "verifier-1"
    assert sent["auth"] == ("cid", "csecret")


@pytest.mark.asyncio
async def test_refresh_uses_the_refresh_grant(monkeypatch):
    monkeypatch.setattr(oauth.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(oauth.settings, "X_CLIENT_ID", "cid")
    monkeypatch.setattr(oauth.settings, "X_CLIENT_SECRET", "csecret")

    await oauth.refresh_access_token("rt-1")

    assert _FakeClient.last["data"] == {
        "grant_type": "refresh_token", "refresh_token": "rt-1", "client_id": "cid",
    }
```

- [ ] **Step 2: Run it and watch it fail**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: FAIL with `AttributeError: module ... has no attribute 'exchange_code'`.

- [ ] **Step 3: Implement**

```python
import httpx


async def _token_request(data: dict) -> dict:
    """POST the token endpoint as a confidential client.

    The client id also goes in the body: X's docs require it for public
    clients and tolerate it alongside HTTP Basic for confidential ones.
    """
    async with httpx.AsyncClient(timeout=20) as http:
        resp = await http.post(
            TOKEN_URL,
            data={**data, "client_id": settings.X_CLIENT_ID},
            auth=(settings.X_CLIENT_ID, settings.X_CLIENT_SECRET),
        )
        resp.raise_for_status()
        return resp.json()


async def exchange_code(code: str, verifier: str) -> dict:
    return await _token_request({
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": settings.X_REDIRECT_URI,
        "code_verifier": verifier,
    })


async def refresh_access_token(refresh_token: str) -> dict:
    return await _token_request({
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })
```

- [ ] **Step 4: Run it and watch it pass**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/oauth.py services/api/tests/test_x_oauth.py
git commit -m "feat(x): token exchange and refresh"
```

### Task 4: The X HTTP client

**Files:**
- Create: `services/api/app/modules/channels/x/client.py`
- Test: `services/api/tests/test_x_client.py`

- [ ] **Step 1: Write the failing test**

```python
import pytest

from app.modules.channels.x.client import XClient, XRateLimited


class _Resp:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class _Http:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def get(self, url, *, params=None, headers=None):
        self.calls.append(("GET", url, params, headers))
        return self.responses.pop(0)

    async def post(self, url, *, json=None, headers=None):
        self.calls.append(("POST", url, json, headers))
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_get_me_unwraps_data():
    client = XClient(access_token="at", http=_Http([_Resp(200, {"data": {"id": "1", "username": "acme"}})]))
    assert await client.get_me() == {"id": "1", "username": "acme"}


@pytest.mark.asyncio
async def test_429_raises_with_retry_after():
    client = XClient(access_token="at", http=_Http([_Resp(429, {}, {"retry-after": "42"})]))
    with pytest.raises(XRateLimited) as err:
        await client.get_me()
    assert err.value.retry_after == 42
```

- [ ] **Step 2: Run it and watch it fail**

Run: `cd services/api && python -m pytest tests/test_x_client.py -q`
Expected: FAIL with `ModuleNotFoundError: ...x.client`.

- [ ] **Step 3: Implement the minimal client**

```python
"""Thin X API v2 client: one place for auth, errors and rate limits."""
from __future__ import annotations

import httpx

API_BASE = "https://api.x.com/2"


class XError(Exception):
    """An X API request failed; ``status`` is X's HTTP status."""

    def __init__(self, status: int, detail: str = ""):
        super().__init__(f"X API {status}: {detail[:200]}")
        self.status = status
        self.detail = detail


class XRateLimited(XError):
    def __init__(self, retry_after: int):
        super().__init__(429, "rate limited")
        self.retry_after = retry_after


class XClient:
    """User-context calls for one connected X account.

    ``http`` is injectable so tests never open a socket. Callers own token
    refresh: this client only sends the token it is given.
    """

    def __init__(self, access_token: str, http: httpx.AsyncClient | None = None):
        self._token = access_token
        self._http = http or httpx.AsyncClient(timeout=20)

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"}

    async def _get(self, path: str, params: dict | None = None) -> dict:
        resp = await self._http.get(API_BASE + path, params=params, headers=self._headers())
        return self._unwrap(resp)

    async def _post(self, path: str, body: dict) -> dict:
        resp = await self._http.post(API_BASE + path, json=body, headers=self._headers())
        return self._unwrap(resp)

    @staticmethod
    def _unwrap(resp) -> dict:
        if resp.status_code == 429:
            raise XRateLimited(int(resp.headers.get("retry-after") or 60))
        if resp.status_code >= 400:
            raise XError(resp.status_code, str(resp.json())[:500])
        return resp.json()

    async def get_me(self) -> dict:
        return (await self._get("/users/me", {"user.fields": "id,name,username,profile_image_url,description,public_metrics"}))["data"]
```

- [ ] **Step 4: Run it and watch it pass**

Run: `cd services/api && python -m pytest tests/test_x_client.py -q`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/client.py services/api/tests/test_x_client.py
git commit -m "feat(x): API client with rate-limit errors"
```

### Task 5: Connect service and endpoints

**Files:**
- Create: `services/api/app/modules/channels/x/service.py`
- Create: `services/api/app/modules/channels/x/router.py`
- Modify: `services/api/app/modules/channels/models.py` (add `XOAuthTransaction`)
- Modify: `services/api/app/modules/channels/router.py` (mount the X router)
- Test: `services/api/tests/test_x_oauth.py`

- [ ] **Step 1: Add the transaction model**

Mirror `MetaOAuthTransaction` (`meta/models.py:110`): server-side state, tenant binding, one-time use.

```python
class XOAuthTransaction(Base):
    """Server-side X OAuth state: tenant binding, PKCE verifier, one-time use."""
    __tablename__ = "x_oauth_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_verifier: Mapped[str] = mapped_column(String(128))
    next_path: Mapped[str | None] = mapped_column(String(200), nullable=True)
    frontend_origin: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
```

Generate the migration: `cd services/api && alembic revision --autogenerate -m "x_oauth_transactions"` then review it (AGENTS.md: migrations must be idempotent and `down_revision` must point at the current head).

- [ ] **Step 2: Write the failing service test**

```python
@pytest.mark.asyncio
async def test_connect_state_is_tenant_bound_and_one_time(db, monkeypatch):
    from app.modules.channels.x import oauth, service
    from app.modules.channels.x.client import XClient

    monkeypatch.setattr(service.settings, "X_CONNECT_ENABLED", True)
    monkeypatch.setattr(oauth, "exchange_code", _tokens)
    monkeypatch.setattr(XClient, "get_me", _me)

    url = await service.start_connect(db, "tenant-a")
    state = parse_qs(urlparse(url).query)["state"][0]

    channel = await service.complete_connect(db, state=state, code="c1")
    assert channel.platform == "x"
    assert channel.platform_user_id == "2244994945"
    assert channel.access_token and channel.access_token != "at"  # encrypted

    with pytest.raises(ValueError):
        await service.complete_connect(db, state=state, code="c2")  # reused
```

with helpers:

```python
async def _tokens(code, verifier):
    return {"access_token": "at", "refresh_token": "rt", "expires_in": 7200}

async def _me(self):
    return {"id": "2244994945", "username": "XDevelopers", "name": "Developers"}
```

- [ ] **Step 3: Run it and watch it fail**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: FAIL (`service` has no `start_connect`).

- [ ] **Step 4: Implement the service**

```python
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import select

from ....config import settings
from ..models import Channel, XOAuthTransaction
from ..service import encrypt_token
from . import oauth
from .client import XClient


def _state_hash(state: str) -> str:
    return sha256(state.encode()).hexdigest()


async def start_connect(db, tenant_id: str, *, next_path: str | None = None,
                        origin: str | None = None) -> str:
    """Create a one-time OAuth transaction; return the X authorize URL."""
    if not settings.X_CONNECT_ENABLED:
        raise ValueError("X connections are paused")
    state = secrets.token_urlsafe(32)
    verifier, challenge = oauth.pkce_pair()
    db.add(XOAuthTransaction(
        tenant_id=tenant_id, state_hash=_state_hash(state),
        code_verifier=verifier, next_path=next_path, frontend_origin=origin,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
    ))
    await db.commit()
    return oauth.authorize_url(state, challenge)


async def complete_connect(db, *, state: str, code: str) -> Channel:
    """Consume the state, exchange the code, upsert the X channel."""
    row = (
        await db.execute(
            select(XOAuthTransaction)
            .where(XOAuthTransaction.state_hash == _state_hash(state))
            .with_for_update()
        )
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if row is None or row.status != "pending" or row.expires_at <= now:
        raise ValueError("invalid or expired state")
    row.status = "completed"  # claim before the network call: no double use

    tokens = await oauth.exchange_code(code, row.code_verifier)
    me = await XClient(tokens["access_token"]).get_me()
    channel = (
        await db.execute(
            select(Channel).where(
                Channel.user_id == row.tenant_id,
                Channel.platform == "x",
                Channel.listing_key == me["id"],
            )
        )
    ).scalar_one_or_none() or Channel(
        id=str(uuid.uuid4()), user_id=row.tenant_id, platform="x",
        platform_user_id=me["id"], listing_key=me["id"],
    )
    channel.display_name = me.get("name") or me.get("username")
    channel.access_token = encrypt_token(tokens["access_token"])
    channel.refresh_token = encrypt_token(tokens.get("refresh_token") or "")
    channel.token_expires_at = now + timedelta(seconds=int(tokens.get("expires_in") or 7200))
    channel.status = "active"
    channel.metadata_json = json.dumps({
        "username": me.get("username"), "name": me.get("name"),
        "profile_image_url": me.get("profile_image_url"),
    })
    db.add(channel)
    await db.commit()
    await db.refresh(channel)
    return channel
```

- [ ] **Step 5: Add the router (gated by the flag)**

```python
router = APIRouter(prefix="/api/v1/channels/x", tags=["x"])


@router.post("/connect")
async def connect(
    ctx: TenantContext = Depends(require_perm("channels.connect")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not settings.X_CONNECT_ENABLED:
        raise HTTPException(403, "X connections are paused for now.")
    return {"authorize_url": await _service.start_connect(db, tenant_id_of(user))}


@router.get("/callback")
async def callback(code: str, state: str, db: AsyncSession = Depends(get_db)):
    try:
        await _service.complete_connect(db, state=state, code=code)
    except ValueError:
        raise HTTPException(400, "Invalid or expired X connect request")
    return RedirectResponse(f"{settings.FRONTEND_URL}/dashboard/channels/x?connected=1")
```

Mount it in `channels/router.py` next to the Meta router.

- [ ] **Step 6: Run the tests**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: PASS (all X OAuth tests)

- [ ] **Step 7: Commit**

```bash
git add services/api/app/modules/channels/x services/api/app/modules/channels/models.py services/api/app/modules/channels/router.py services/api/alembic/versions services/api/tests/test_x_oauth.py
git commit -m "feat(x): OAuth connect flow and channel persistence"
```

### Task 6: Web connect flow and hub

**Files:**
- Create: `apps/web/app/dashboard/channels/x/connect/page.tsx`
- Create: `apps/web/app/dashboard/channels/x/page.tsx`
- Create: `apps/web/components/channels/connect/XConnectFlow.tsx`
- Modify: `apps/web/components/dashboard/ChannelWorkspace.tsx` (`PLATFORM_BY_SLUG.x = "x"`)
- Modify: `apps/web/app/dashboard/channels/page.tsx` (X card only when the flag is on)
- Test: `apps/web/app/dashboard/channels/x/page.test.tsx`

- [ ] **Step 1: Write the failing test**

```tsx
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

import ConnectXPage from "./connect/page";

describe("X connect page", () => {
  it("shows the connect action", () => {
    render(<ConnectXPage />);
    expect(screen.getByRole("button", { name: /connect x/i })).toBeInTheDocument();
  });
});
```

- [ ] **Step 2: Run it and watch it fail**

Run: `cd apps/web && npx vitest run app/dashboard/channels/x/page.test.tsx`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement the connect page**

```tsx
"use client";

import { useState } from "react";
import { apiFetch } from "@/lib/api-rag";

export default function ConnectXPage() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function connect() {
    setBusy(true);
    setError(null);
    try {
      const data = await apiFetch("/api/v1/channels/x/connect", { method: "POST" });
      if (typeof data?.authorize_url !== "string") throw new Error("no url");
      window.location.href = data.authorize_url;
    } catch {
      setError("Could not start X connect. Please try again.");
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-lg p-6">
      <h1 className="text-[20px] font-bold text-ink">Connect X</h1>
      <p className="mt-1 text-[13px] text-ink/60">
        Sign in to the X account this business uses. Sayvors reads and answers
        its DMs and mentions.
      </p>
      {error && <p role="alert" className="mt-3 text-[13px] font-semibold text-red-600">{error}</p>}
      <button
        onClick={connect}
        disabled={busy}
        className="mt-4 rounded-[24px] bg-deep-violet px-4 py-2 text-[13px] font-semibold text-white disabled:opacity-60"
      >
        {busy ? "Opening X…" : "Connect X"}
      </button>
    </div>
  );
}
```

- [ ] **Step 4: The hub page**

`app/dashboard/channels/x/page.tsx` renders the connected account (from `GET /api/v1/channels?platform=x`), the DM tab, and the mentions tab. Start with an honest empty state; reuse `ChannelWorkspace` for the shell and add the `x` platform mapping. `apps/web/lib/channel-data.ts` already has the X entry.

- [ ] **Step 5: Flag-gate the channels-page card**

In `app/dashboard/channels/page.tsx`, render the X card only when `process.env.NEXT_PUBLIC_X_CONNECT_ENABLED === "true"` and link it to `/dashboard/channels/x/connect`.

- [ ] **Step 6: Verify**

Run: `cd apps/web && npx tsc --noEmit && npx vitest run app/dashboard/channels/x && npm run build`
Expected: tsc clean, tests pass, build succeeds.

- [ ] **Step 7: Commit**

```bash
git add apps/web/app/dashboard/channels/x apps/web/components/channels/connect/XConnectFlow.tsx apps/web/components/dashboard/ChannelWorkspace.tsx apps/web/app/dashboard/channels/page.tsx
git commit -m "feat(web): X connect flow and channel hub"
```

---

## Phase 1: Inbound events and DM ingestion

### Task 7: XAA subscription management

**Files:**
- Create: `services/api/app/modules/channels/x/activity.py`
- Modify: `services/api/app/modules/channels/models.py` (add `XActivitySubscription`)
- Test: `services/api/tests/test_x_activity.py`

- [ ] **Step 1: Model**

```python
class XActivitySubscription(Base):
    """One XAA subscription per (channel, event type)."""
    __tablename__ = "x_activity_subscriptions"
    __table_args__ = (UniqueConstraint("channel_id", "event_type", name="uq_x_activity_channel_event"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    channel_id: Mapped[str] = mapped_column(String(36), index=True)
    subscription_id: Mapped[str] = mapped_column(String(64), unique=True)
    event_type: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
```

- [ ] **Step 2: Failing test**

```python
@pytest.mark.asyncio
async def test_connect_subscribes_to_dm_and_mention_events(db, monkeypatch):
    from app.modules.channels.x import activity

    created = []
    async def _create(token, user_id, event_type):
        created.append(event_type)
        return {"subscription_id": f"sub-{event_type}"}
    monkeypatch.setattr(activity, "_create", _create)

    await activity.ensure_subscriptions(db, channel=_channel(), user_token="ut")

    assert created == ["dm.received", "post.mention.create", "post.reply.create"]
```

- [ ] **Step 3: Implement**

```python
EVENTS = ("dm.received", "post.mention.create", "post.reply.create")


async def _create(user_token: str, user_id: str, event_type: str) -> dict:
    """Private events require user context, so the channel token is used."""
    async with httpx.AsyncClient(timeout=20) as http:
        resp = await http.post(
            "https://api.x.com/2/activity/subscriptions",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "event_type": event_type,
                "filter": {"user_id": user_id},
                "webhook_id": settings.X_WEBHOOK_ID,
                "tag": f"sayvors:{event_type}",
            },
        )
        resp.raise_for_status()
        return resp.json()["data"]


async def ensure_subscriptions(db, *, channel, user_token: str) -> None:
    """Create the missing subscriptions for one connected account.

    Idempotent: an existing row (or a DuplicateSubscription from X) is fine.
    """
    existing = {
        r.event_type for r in (
            await db.execute(select(XActivitySubscription).where(
                XActivitySubscription.channel_id == channel.id
            ))
        ).scalars().all()
    }
    for event_type in EVENTS:
        if event_type in existing:
            continue
        try:
            data = await _create(user_token, channel.platform_user_id, event_type)
        except XError as e:
            logger.warning("XAA subscribe failed channel=%s event=%s: %s", channel.id, event_type, e)
            continue
        db.add(XActivitySubscription(
            channel_id=channel.id, subscription_id=data["subscription_id"], event_type=event_type,
        ))
    await db.commit()
```

- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_activity.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/activity.py services/api/app/modules/channels/models.py services/api/tests/test_x_activity.py
git commit -m "feat(x): XAA subscription management"
```

### Task 8: CRC and signature verification

**Files:**
- Create: `services/api/app/modules/channels/x/webhooks.py`
- Test: `services/api/tests/test_x_webhooks.py`

Security: the CRC endpoint must validate the request **before** signing anything, or anyone who knows the URL can make it sign an attacker-chosen payload. X's `crc_token` is always 48 URL-safe Base64 characters.

- [ ] **Step 1: Write the failing tests**

```python
import base64
import hashlib
import hmac

from app.modules.channels.x import webhooks as wh

SECRET = "client-secret"
TOKEN = "a" * 48


def _sign(message: bytes) -> str:
    digest = hmac.new(SECRET.encode(), message, hashlib.sha256).digest()
    return "sha256=" + base64.b64encode(digest).decode()


def test_crc_rejects_a_token_that_is_not_x_shaped():
    assert wh.crc_response(SECRET, "hello", "", _sign(b"hello")) is None


def test_crc_rejects_a_bad_request_signature():
    nonce = "n1"
    assert wh.crc_response(SECRET, TOKEN, nonce, "sha256=wrong") is None


def test_crc_signs_only_the_token_after_validation():
    nonce = "n1"
    request_sig = _sign(f"crc_token={TOKEN}&nonce={nonce}".encode())
    assert wh.crc_response(SECRET, TOKEN, nonce, request_sig) == {
        "response_token": _sign(TOKEN.encode())
    }


def test_signature_verification_rejects_a_tampered_body():
    body = b'{"data": {"event_uuid": "1"}}'
    assert wh.verify_signature(SECRET, body, _sign(body)) is True
    assert wh.verify_signature(SECRET, body + b" ", _sign(body)) is False
    assert wh.verify_signature(SECRET, body, None) is False
```

- [ ] **Step 2: Run and watch it fail**

Run: `cd services/api && python -m pytest tests/test_x_webhooks.py -q`
Expected: FAIL (`No module named ...x.webhooks`).

- [ ] **Step 3: Implement**

```python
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
    token covers the ``crc_token`` alone.
    """
    if not crc_token or not CRC_TOKEN.fullmatch(crc_token):
        return None
    if not verify_signature(
        secret, f"crc_token={crc_token}&nonce={nonce}".encode(), signature
    ):
        return None
    return {"response_token": _sign(secret, crc_token.encode())}
```

- [ ] **Step 4: Run and watch it pass**

Run: `cd services/api && python -m pytest tests/test_x_webhooks.py -q`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/webhooks.py services/api/tests/test_x_webhooks.py
git commit -m "feat(x): webhook CRC and signature verification"
```

### Task 9: Webhook ingress through the outbox

**Files:**
- Create: `services/api/app/modules/channels/x/webhook_router.py`
- Modify: `services/api/app/modules/channels/models.py` (add `XWebhookEvent`)
- Modify: `services/api/app/modules/channels/router.py` (mount it)
- Test: `services/api/tests/test_x_webhooks.py`

- [ ] **Step 1: The raw event model**

```python
class XWebhookEvent(Base):
    """One raw XAA delivery, kept for replay and debugging.

    ``event_uuid`` is X's delivery id and is unique: X retries and can deliver
    duplicates, and the unique constraint is what makes ingestion idempotent.
    """
    __tablename__ = "x_webhook_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    event_uuid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
```

Add it to the same Alembic migration as `XOAuthTransaction`.

- [ ] **Step 2: Failing test (CRC + signed POST + duplicate)**

```python
@pytest.mark.asyncio
async def test_crc_and_signed_event(client, monkeypatch):
    from app.modules.channels.x import webhook_router
    monkeypatch.setattr(webhook_router.settings, "X_CLIENT_SECRET", SECRET)

    nonce = "n1"
    sig = _sign(f"crc_token={TOKEN}&nonce={nonce}".encode())
    res = client.get(f"/api/v1/channels/x/webhooks?crc_token={TOKEN}&nonce={nonce}",
                     headers={"X-Twitter-Webhooks-Signature-OAuth2": sig})
    assert res.status_code == 200 and res.json()["response_token"].startswith("sha256=")

    body = json.dumps({"data": {"event_uuid": "evt-1", "event_type": "dm.received", "payload": {}}}).encode()
    headers = {"X-Twitter-Webhooks-Signature-OAuth2": _sign(body)}
    assert client.post("/api/v1/channels/x/webhooks", content=body, headers=headers).status_code == 200
    # X retries: the same event_uuid must not enqueue twice.
    assert client.post("/api/v1/channels/x/webhooks", content=body, headers=headers).status_code == 200
```

- [ ] **Step 3: Implement the router (fast path only)**

```python
router = APIRouter(prefix="/api/v1/channels/x/webhooks", tags=["x-webhooks"])
X_EVENTS_TOPIC = "x-events"


@router.get("")
async def crc(
    crc_token: str = Query(""),
    nonce: str = Query(""),
    request: Request = None,
):
    signature = request.headers.get("X-Twitter-Webhooks-Signature-OAuth2") \
        or request.headers.get("X-Twitter-Webhooks-Signature")
    body = crc_response(settings.X_CLIENT_SECRET, crc_token, nonce, signature)
    if body is None:
        logger.warning("X webhook CRC rejected")
        return Response(status_code=400, content="Invalid CRC request")
    return body


@router.post("")
async def ingress(request: Request, db: AsyncSession = Depends(get_db)):
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:  # 1 MB, same cap as the Meta ingress
        return Response(status_code=413)
    signature = request.headers.get("X-Twitter-Webhooks-Signature-OAuth2") \
        or request.headers.get("X-Twitter-Webhooks-Signature")
    if not verify_signature(settings.X_CLIENT_SECRET, raw, signature):
        return Response(status_code=403, content="Invalid signature")

    data = json.loads(raw or b"{}")
    events = data if isinstance(data, list) else [data]
    for event in events:
        envelope = event.get("data", event) if isinstance(event, dict) else {}
        event_uuid = str(envelope.get("event_uuid") or "")
        if not event_uuid:
            continue
        db.add(XWebhookEvent(
            event_uuid=event_uuid,
            event_type=str(envelope.get("event_type") or "unknown"),
            payload=envelope,
        ))
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()  # duplicate delivery: already handled
            continue
        await enqueue_event_in(
            db, "x.event", {"event_uuid": event_uuid}, topic=X_EVENTS_TOPIC,
            dedupe_key=f"x:{event_uuid}",
        )
    await db.commit()
    return {"status": "ok"}
```

- [ ] **Step 4: Register the webhook with X (once per app)**

Add `scripts/x_register_webhook.py` (operator command, app bearer token):

```python
POST https://api.x.com/2/webhooks  {"url": settings.X_WEBHOOK_URL}
# -> save data.id as X_WEBHOOK_ID; PUT /2/webhooks/:id re-runs the CRC.
```

This is run manually after deploying a public HTTPS URL (no port). Document it in `docs/api/webhooks.md`.

- [ ] **Step 5: Run the tests**

Run: `cd services/api && python -m pytest tests/test_x_webhooks.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add services/api/app/modules/channels/x/webhook_router.py services/api/app/modules/channels/models.py services/api/app/modules/channels/router.py services/api/tests/test_x_webhooks.py scripts/x_register_webhook.py
git commit -m "feat(x): webhook ingress with CRC, signatures and outbox"
```

### Task 10: The `x-events` topic and worker registration

**Files:**
- Modify: `services/api/app/modules/kafka/topics.py`
- Modify: `services/api/app/workers/main.py`
- Create: `services/api/app/modules/channels/x/events_worker.py`

- [ ] **Step 1: Add the topic** next to `("meta-events", 12, 1)`:

```python
    ("x-events", 12, 1),
```

- [ ] **Step 2: Register the loop** in `workers/main.py` next to `"meta-events-ai-replies"`:

```python
        "x-events": run_x_events_worker,
```

and import it with the other worker imports.

- [ ] **Step 3: Worker loop** (same structure as `run_meta_events_worker`, `meta_events_worker.py:307-380`: one message per poll, commit after the DB outcome, recreate the consumer on failure):

```python
TOPIC = "x-events"
GROUP_ID = "x-events-replier"


async def run_x_events_worker() -> None:
    """Consume the X events stream until cancelled."""
    from ...kafka import client as kafka_client

    while True:
        consumer = None
        try:
            if not kafka_client.is_kafka_available(GROUP_ID):
                await asyncio.sleep(5)
                continue
            consumer = await kafka_client.create_consumer(
                GROUP_ID, [TOPIC], max_poll_records=1,
            )
            async for msg in consumer:
                envelope = _decode_message(msg.value)  # same JSON envelope as Meta
                if envelope is None:
                    await consumer.commit()
                    continue
                async with async_session() as db:
                    await process_envelope(db, envelope)
                await consumer.commit()  # DB outcome is durable here
        except asyncio.CancelledError:
            if consumer is not None:
                await consumer.stop()
            raise
        except Exception:
            logger.exception("x events consumer failed — re-creating")
            kafka_client.mark_kafka_unavailable(GROUP_ID)
            if consumer is not None:
                await consumer.stop()
            await asyncio.sleep(5)
```

- [ ] **Step 4: Verify**

Run: `cd services/api && python -c "from app.modules.channels.x import events_worker; print(events_worker.TOPIC)"`
Expected: `x-events`

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/kafka/topics.py services/api/app/workers/main.py services/api/app/modules/channels/x/events_worker.py
git commit -m "feat(x): x-events topic and worker registration"
```

### Task 11: Normalise XAA DM events

**Files:**
- Create: `services/api/app/modules/channels/x/normalizer.py`
- Test: `services/api/tests/test_x_normalizer.py`

- [ ] **Step 1: Failing test**

```python
from app.modules.channels.x.normalizer import normalize_dm

ENVELOPE = {
    "event_type": "dm.received",
    "payload": {
        "direct_message_events": [{
            "type": "message_create",
            "id": "2080765901528535096",
            "created_timestamp": "1784928224372",
            "message_create": {
                "target": {"recipient_id": "111"},
                "sender_id": "222",
                "message_data": {"text": "hello!"},
            },
        }],
        "users": {"222": {"data": {"id": "222", "name": "Other User", "username": "OtherUser"}}},
    },
}


def test_dm_received_becomes_one_inbound_message():
    [dm] = normalize_dm(ENVELOPE, connected_user_id="111")
    assert dm.event_id == "2080765901528535096"
    assert dm.sender_id == "222"
    assert dm.sender_name == "Other User"
    assert dm.sender_username == "OtherUser"
    assert dm.text == "hello!"


def test_a_message_sent_by_the_connected_account_is_not_inbound():
    envelope = {"payload": {"direct_message_events": [{
        **ENVELOPE["payload"]["direct_message_events"][0],
        "message_create": {
            "target": {"recipient_id": "222"}, "sender_id": "111",
            "message_data": {"text": "from us"},
        },
    }]}}
    assert normalize_dm(envelope, connected_user_id="111") == []
```

- [ ] **Step 2: Run it and watch it fail**

Run: `cd services/api && python -m pytest tests/test_x_normalizer.py -q`
Expected: FAIL (`No module named ...x.normalizer`).

- [ ] **Step 3: Implement**

```python
"""XAA envelopes -> the internal shapes the inbox already understands."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class InboundDm:
    event_id: str
    sender_id: str
    sender_name: str
    sender_username: str
    sender_avatar: str
    text: str
    created_at: datetime
    attachments: tuple[dict, ...] = ()


def _user(users: dict, user_id: str) -> dict:
    return ((users.get(user_id) or {}).get("data") or {})


def normalize_dm(envelope: dict, *, connected_user_id: str) -> list[InboundDm]:
    """One envelope -> inbound DMs only; echoes of our own sends are dropped.

    The payload is X's legacy DM shape (``direct_message_events`` plus a
    ``users`` map), even when the envelope arrived through the Activity API.
    """
    payload = envelope.get("payload") or {}
    users = payload.get("users") or {}
    out: list[InboundDm] = []
    for event in payload.get("direct_message_events") or []:
        if not isinstance(event, dict) or event.get("type") != "message_create":
            continue
        create = event.get("message_create") or {}
        sender = str(create.get("sender_id") or "")
        recipient = str((create.get("target") or {}).get("recipient_id") or "")
        if not sender or sender == connected_user_id or recipient != connected_user_id:
            continue
        data = create.get("message_data") or {}
        author = _user(users, sender)
        out.append(InboundDm(
            event_id=str(event.get("id") or ""),
            sender_id=sender,
            sender_name=str(author.get("name") or author.get("username") or sender),
            sender_username=str(author.get("username") or ""),
            sender_avatar=str(author.get("profile_image_url") or ""),
            text=str(data.get("text") or ""),
            created_at=datetime.fromtimestamp(
                int(event.get("created_timestamp") or 0) / 1000, tz=timezone.utc
            ),
            attachments=tuple(data.get("attachments") or data.get("attachment") or ()),
        ))
    return [dm for dm in out if dm.event_id]
```

- [ ] **Step 4: Run and watch it pass**

Run: `cd services/api && python -m pytest tests/test_x_normalizer.py -q`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/normalizer.py services/api/tests/test_x_normalizer.py
git commit -m "feat(x): normalise inbound DM events"
```

### Task 12: Ingest DMs into the inbox tables

**Files:**
- Create: `services/api/app/modules/channels/x/events_worker.py` (extend Task 10's skeleton)
- Test: `services/api/tests/test_x_events_worker.py`

- [ ] **Step 1: Failing test**

```python
@pytest.mark.asyncio
async def test_the_same_dm_twice_is_stored_once(db, x_channel):
    from app.modules.channels.x.events_worker import ingest_dm
    from app.modules.channels.x.normalizer import InboundDm
    from sqlalchemy import func, select
    from app.modules.channels.models import ChannelMessage

    dm = InboundDm(event_id="m1", sender_id="222", sender_name="Other",
                   sender_username="other", sender_avatar="", text="hi",
                   created_at=datetime.now(timezone.utc))
    assert await ingest_dm(db, x_channel, dm) is True
    assert await ingest_dm(db, x_channel, dm) is False
    count = (await db.execute(select(func.count()).select_from(ChannelMessage))).scalar_one()
    assert count == 1
```

- [ ] **Step 2: Implement**

```python
async def ingest_dm(db, channel, dm: InboundDm) -> bool:
    """Store one inbound DM; False when the platform id was already seen.

    X's user id goes in contact_phone: it is the generic per-channel contact
    identity the inbox/thread code already keys on. platform_message_id's
    partial unique index is the real dedupe, this check just avoids the error.
    """
    seen = (
        await db.execute(
            select(ChannelMessage.id).where(
                ChannelMessage.platform_message_id == dm.event_id
            )
        )
    ).scalar_one_or_none()
    if seen:
        return False
    db.add(ChannelMessage(
        id=str(uuid.uuid4()),
        channel_id=channel.id,
        platform_message_id=dm.event_id,
        direction="inbound",
        content=dm.text,
        content_type="text",
        status="delivered",
        contact_phone=dm.sender_id,
        contact_phone_hash=hashlib.sha256(dm.sender_id.encode()).hexdigest(),
        contact_name=dm.sender_name,
    ))
    await db.commit()
    return True
```

Then `process_envelope` loads the `XWebhookEvent`, finds the channel by `filter.user_id`, normalizes, ingests, marks `processed_at`, and in Phase 2 calls the reply path.

- [ ] **Step 3: Run**

Run: `cd services/api && python -m pytest tests/test_x_events_worker.py -q`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/channels/x/events_worker.py services/api/tests/test_x_events_worker.py
git commit -m "feat(x): ingest normalised DMs into the inbox"
```

### Task 13: Polling fallback (`GET /2/dm_events`)

**Files:**
- Create: `services/api/app/modules/channels/x/poll_worker.py`
- Modify: `services/api/app/workers/main.py`
- Test: `services/api/tests/test_x_poll_worker.py`

DM lookup allows only **15 requests / 15 min per user**, so polling is a backfill safety net, not the primary path.

- [ ] **Step 1: Failing test** with a fake client returning two pages, asserting both pages are ingested in order and that the last event id is persisted for the next run.
- [ ] **Step 2: Implement**

```python
async def poll_channel(db, channel, client) -> int:
    """Fetch new DM events since the last poll; returns how many were stored.

    Runs at most once every 15 minutes per channel (the endpoint's own per-user
    limit) and only when the channel has no healthy webhook delivery.
    """
    cursor = str((channel_meta(channel) or {}).get("x_dm_since_id") or "")
    stored = 0
    while True:
        params = {
            "max_results": 100,
            "dm_event.fields": "id,text,created_at,sender_id,dm_conversation_id,event_type,attachments",
            "expansions": "sender_id",
            "user.fields": "name,username,profile_image_url",
        }
        if cursor:
            params["since_id"] = cursor
        page = await client.get_dm_events(params)  # GET /2/dm_events
        users = {
            str(u.get("id")): {"data": u}
            for u in (page.get("includes") or {}).get("users") or []
        }
        for event in page.get("data") or []:
            envelope = {"payload": {
                "direct_message_events": [event], "users": users,
            }}
            for dm in normalize_dm(envelope, connected_user_id=channel.platform_user_id):
                if await ingest_dm(db, channel, dm):
                    stored += 1
            cursor = str(event.get("id") or cursor)
        if not (page.get("meta") or {}).get("next_token"):
            break
    # Persist the cursor in metadata_json.
    ...
    return stored
```

- [ ] **Step 3: Register** the loop as `"x-dm-poll"` in `workers/main.py`, cadence 15 minutes, gated by `X_CONNECT_ENABLED`.
- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_poll_worker.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/poll_worker.py services/api/app/workers/main.py services/api/tests/test_x_poll_worker.py
git commit -m "feat(x): bounded DM polling fallback"
```

---

## Phase 2: AI replies and outbound DMs

### Task 14: Share the reply generator

**Files:**
- Create: `services/api/app/modules/assistant/replies.py`
- Modify: `services/api/app/modules/channels/meta/consumer.py` (import it, delete the local copy)
- Test: `services/api/tests/test_reply_context.py` (plus the existing consumer tests)

- [ ] **Step 1: Move `_generate_reply` verbatim** (`meta/consumer.py:662-936`) into `assistant/replies.py` as `generate_reply(...)` with the same signature and body. Keep the `platform` argument: the persona differs (WhatsApp buttons, X 280-char limit).
- [ ] **Step 2: In `meta/consumer.py`** replace the function with an import alias so every existing call site and monkeypatch keeps working:

```python
from ...assistant.replies import generate_reply as _generate_reply
```

- [ ] **Step 3: Run the existing consumer tests unchanged**

Run: `cd services/api && python -m pytest tests/test_reply_context.py tests/test_response_style.py tests/test_meaning_layer.py -q`
Expected: PASS. A pure move must not change behavior; if a test fails, the move was not pure.

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/assistant/replies.py services/api/app/modules/channels/meta/consumer.py
git commit -m "refactor(assistant): share the reply generator with non-Meta channels"
```

### Task 15: Send DMs

**Files:**
- Create: `services/api/app/modules/channels/x/send.py`
- Modify: `services/api/app/modules/channels/x/client.py` (add DM methods)
- Test: `services/api/tests/test_x_send.py`

- [ ] **Step 1: Failing test**

```python
@pytest.mark.asyncio
async def test_reply_to_an_existing_conversation_uses_its_id():
    http = _Http([_Resp(200, {"data": {"dm_conversation_id": "c1", "dm_event_id": "e9"}})])
    client = XClient(access_token="at", http=http)

    sent = await send_dm(client, conversation_id="c1", participant_id="222", text="hello")

    assert sent["dm_event_id"] == "e9"
    assert http.calls[0][1].endswith("/dm_conversations/c1/messages")


@pytest.mark.asyncio
async def test_a_new_conversation_targets_the_participant():
    http = _Http([_Resp(200, {"data": {"dm_conversation_id": "c1", "dm_event_id": "e9"}})])
    client = XClient(access_token="at", http=http)

    await send_dm(client, conversation_id=None, participant_id="222", text="hello")

    assert http.calls[0][1].endswith("/dm_conversations/with/222/messages")
```

- [ ] **Step 2: Implement**

```python
async def send_dm(
    client: XClient, *, conversation_id: str | None, participant_id: str, text: str
) -> dict:
    """Send one DM and return ``{dm_conversation_id, dm_event_id}``.

    Reusing the conversation id keeps the customer's thread together; X
    creates the conversation on the first participant-addressed message.
    """
    path = (
        f"/dm_conversations/{conversation_id}/messages"
        if conversation_id
        else f"/dm_conversations/with/{participant_id}/messages"
    )
    return (await client._post(path, {"text": text[:10_000]}))["data"]
```

- [ ] **Step 3: Store the outbound row** after a successful send:

```python
db.add(ChannelMessage(
    id=str(uuid.uuid4()), channel_id=channel.id,
    platform_message_id=sent["dm_event_id"], direction="outbound",
    content=text, content_type="text", status="sent",
    contact_phone=contact_id,
    contact_phone_hash=hashlib.sha256(contact_id.encode()).hexdigest(),
))
```

- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_send.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/send.py services/api/app/modules/channels/x/client.py services/api/tests/test_x_send.py
git commit -m "feat(x): send DMs and store the outbound row"
```

### Task 16: The X auto-reply consumer

**Files:**
- Create: `services/api/app/modules/channels/x/consumer.py`
- Modify: `services/api/app/modules/channels/x/events_worker.py`
- Test: `services/api/tests/test_x_consumer.py`

- [ ] **Step 1: Failing test**

```python
@pytest.mark.asyncio
async def test_auto_reply_is_generated_sent_and_stored(db, x_channel, monkeypatch):
    from datetime import datetime, timezone

    from app.modules.channels.x import consumer
    from app.modules.channels.x.normalizer import InboundDm

    def _inbound_dm():
        return InboundDm(
            event_id="m1", sender_id="222", sender_name="Other",
            sender_username="other", sender_avatar="", text="hi",
            created_at=datetime.now(timezone.utc),
        )

    async def _reply(*a, **k):
        return "Hi! How can we help?"
    sent = []
    async def _send(client, **kwargs):
        sent.append(kwargs)
        return {"dm_conversation_id": "conv-1", "dm_event_id": "out-1"}
    monkeypatch.setattr(consumer, "generate_reply", _reply)
    monkeypatch.setattr(consumer, "send_dm", _send)

    await consumer.handle_inbound_dm(db, x_channel, _inbound_dm())

    assert sent == [{"conversation_id": None, "participant_id": "222", "text": "Hi! How can we help?"}]
```

- [ ] **Step 2: Implement `handle_inbound_dm`**

Order matters and mirrors the Meta consumer:

1. Load auto-reply config (`_auto_reply_enabled`), conversation mode (`conversation_mode` from `ChannelThread`), and human-assignment state. Skip when the AI may not answer.
2. Budget guard: `if not await x_budget.available(db, tenant_id): return`.
3. Build history from `ChannelMessage` scoped to the contact.
4. `reply = await generate_reply(db, channel, tenant_id, dm.text, platform="X", contact=dm.sender_id)`.
5. `sent = await send_dm(...)` with the conversation id from the last message's `metadata` (store `dm_conversation_id` in the inbound row's metadata or in `ChannelThread`).
6. Store the outbound row (Task 15).
7. On `XRateLimited`: raise so the outbox retries after `retry_after`; never store a sent row.
8. On `XError`: log, mark the inbound row failed, do not retry a non-idempotent send (ambiguous sends stay ambiguous, like Meta).

- [ ] **Step 3: Wire it** at the end of `process_envelope`.

- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_consumer.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/consumer.py services/api/app/modules/channels/x/events_worker.py services/api/tests/test_x_consumer.py
git commit -m "feat(x): auto-reply to inbound DMs"
```

### Task 17: Token refresh

**Files:**
- Modify: `services/api/app/modules/channels/x/service.py`
- Test: `services/api/tests/test_x_oauth.py`

- [ ] **Step 1: Failing test**: an expired channel refreshes once and stores the rotated refresh token; a second call inside the window makes no HTTP call; `invalid_grant` marks the channel `expired`.

```python
@pytest.mark.asyncio
async def test_expiring_token_is_refreshed_and_rotated(db, x_channel, monkeypatch):
    from app.modules.channels.x import oauth, service

    calls = []
    async def _refresh(rt):
        calls.append(rt)
        return {"access_token": "at2", "refresh_token": "rt2", "expires_in": 7200}
    monkeypatch.setattr(oauth, "refresh_access_token", _refresh)
    x_channel.token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)

    assert await service.fresh_access_token(db, x_channel) == "at2"
    assert x_channel.refresh_token != "rt2"  # encrypted at rest
    assert calls == ["rt-1"]
```

- [ ] **Step 2: Implement `fresh_access_token(db, channel)`** with a 5-minute skew: decrypt the refresh token, call `oauth.refresh_access_token`, re-encrypt and store both tokens + expiry, commit. On a 400 `invalid_grant`, set `channel.status = "expired"` and raise a `ValueError` the caller logs.
- [ ] **Step 3: Call it** before every X API call in the worker (`XClient(await fresh_access_token(db, channel))`).

- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_oauth.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/service.py services/api/tests/test_x_oauth.py
git commit -m "feat(x): refresh and rotate OAuth tokens"
```

### Task 18: DM tab in the web inbox

**Files:**
- Create: `apps/web/components/channels/x/DmTab.tsx`
- Modify: `apps/web/app/dashboard/channels/x/page.tsx`
- Test: `apps/web/components/channels/x/DmTab.test.tsx`

- [ ] **Step 1: Failing test**: renders an X DM thread with the contact's name and a reply box; sending calls `POST /api/v1/channels/{id}/messages` with the text.
- [ ] **Step 2: Implement** the tab by reusing the existing inbox components (`InboxView`, `ChannelWorkspace`) rather than duplicating them. The X channel is just another `Channel` row; only the platform mark differs.
- [ ] **Step 3: Verify**

Run: `cd apps/web && npx tsc --noEmit && npx vitest run components/channels/x && npm run build`
Expected: all clean.

- [ ] **Step 4: Commit**

```bash
git add apps/web/components/channels/x/DmTab.tsx apps/web/app/dashboard/channels/x/page.tsx
git commit -m "feat(web): X DM tab"
```

---

## Phase 3: Mentions and reply threads

### Task 19: Normalise mention and reply events

**Files:**
- Modify: `services/api/app/modules/channels/x/normalizer.py`
- Test: `services/api/tests/test_x_normalizer.py`

- [ ] **Step 1: Failing test**

```python
def test_a_mention_carries_the_post_and_its_author():
    envelope = {
        "event_type": "post.mention.create",
        "payload": {"id": "9001", "text": "hey @acme", "author_id": "222",
                    "conversation_id": "9001"},
        "includes": {"users": [{"id": "222", "name": "Other", "username": "other"}]},
    }
    [post] = normalize_post_event(envelope)
    assert post.post_id == "9001"
    assert post.author_id == "222"
    assert post.kind == "mention"
    assert post.text == "hey @acme"
```

- [ ] **Step 2: Implement**

```python
@dataclass(frozen=True)
class InboundPost:
    post_id: str
    author_id: str
    author_name: str
    author_username: str
    text: str
    kind: str            # "mention" | "reply" | "quote" | "repost"
    conversation_id: str
    in_reply_to: str | None
    created_at: datetime
    referenced_post_id: str | None = None


_KINDS = {
    "post.mention.create": "mention",
    "post.reply.create": "reply",
    "post.quote.create": "quote",
    "post.repost.create": "repost",
}


def normalize_post_event(envelope: dict) -> list[InboundPost]:
    kind = _KINDS.get(str(envelope.get("event_type") or ""))
    payload = envelope.get("payload") or {}
    if kind is None or not payload.get("id"):
        return []
    users = {
        str(u.get("id")): u
        for u in (envelope.get("includes") or {}).get("users") or []
    }
    author_id = str(payload.get("author_id") or "")
    author = users.get(author_id) or {}
    refs = payload.get("referenced_tweets") or []
    return [InboundPost(
        post_id=str(payload["id"]),
        author_id=author_id,
        author_name=str(author.get("name") or author.get("username") or author_id),
        author_username=str(author.get("username") or ""),
        text=str(payload.get("text") or ""),
        kind=kind,
        conversation_id=str(payload.get("conversation_id") or payload["id"]),
        in_reply_to=str(payload.get("in_reply_to_tweet_id") or "") or None,
        created_at=_parse_ts(payload.get("created_at")),
        referenced_post_id=(
            str((refs[0] or {}).get("id") or "") if refs else None
        ),
    )]
```

- [ ] **Step 3: Run**

Run: `cd services/api && python -m pytest tests/test_x_normalizer.py -q`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/channels/x/normalizer.py services/api/tests/test_x_normalizer.py
git commit -m "feat(x): normalise mention and reply events"
```

### Task 20: Mentions backfill

**Files:**
- Create: `services/api/app/modules/channels/x/poll_worker.py` (extend)
- Test: `services/api/tests/test_x_poll_worker.py`

- [ ] **Step 1: Failing test**: two pages from `GET /2/users/:id/mentions` are stored once each, and `since_id` advances.
- [ ] **Step 2: Implement `backfill_mentions(db, channel, client)`** with `max_results=100`, `since_id` from `metadata_json["x_mentions_since_id"]`, and `tweet.fields=id,text,author_id,conversation_id,created_at,referenced_tweets`.
- [ ] **Step 3: Register** the loop `"x-mentions-poll"` (every 15 minutes; the endpoint allows 300 requests/15 min per user).
- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_poll_worker.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/poll_worker.py services/api/tests/test_x_poll_worker.py
git commit -m "feat(x): mentions backfill"
```

### Task 21: Public replies

**Files:**
- Create: `services/api/app/modules/channels/x/publish.py` (first function; extended in Phase 4)
- Test: `services/api/tests/test_x_publish.py`

- [ ] **Step 1: Failing test**

```python
@pytest.mark.asyncio
async def test_a_reply_targets_the_original_post():
    http = _Http([_Resp(201, {"data": {"id": "new-1", "text": "@other hi"}})])
    client = XClient(access_token="at", http=http)

    post_id = await reply_to_post(client, post_id="9001", text="@other hi")

    assert post_id == "new-1"
    assert http.calls[0][2] == {
        "text": "@other hi",
        "reply": {"in_reply_to_tweet_id": "9001"},
    }
```

- [ ] **Step 2: Implement**

```python
async def reply_to_post(client: XClient, *, post_id: str, text: str) -> str:
    """Reply publicly to a Post; returns the new Post id."""
    data = await client._post("/tweets", {
        "text": text[:280],
        "reply": {"in_reply_to_tweet_id": post_id},
    })
    return str(data["data"]["id"])


async def create_post(client: XClient, *, text: str, media_ids: list[str] | None = None,
                      reply_settings: str | None = None) -> str:
    body: dict = {"text": text}
    if media_ids:
        body["media"] = {"media_ids": media_ids}
    if reply_settings:
        body["reply_settings"] = reply_settings
    return str((await client._post("/tweets", body))["data"]["id"])
```

- [ ] **Step 3: Approval policy**: public replies default to `approval_mode="approval"` (draft stored, human sends), unlike private DMs. Never auto-post publicly for a tenant that has not opted in. Add a settings row `x_public_reply_mode` (`draft` | `auto`) with `draft` as the default.
- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_publish.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/publish.py services/api/tests/test_x_publish.py
git commit -m "feat(x): public replies with draft-first policy"
```

### Task 22: Mentions tab

**Files:**
- Create: `apps/web/components/channels/x/MentionsTab.tsx`
- Modify: `apps/web/app/dashboard/channels/x/page.tsx`
- Test: `apps/web/components/channels/x/MentionsTab.test.tsx`

- [ ] **Step 1: Failing test**: a mention renders with author, text and a "Reply" action; a draft shows "Send" and "Discard".
- [ ] **Step 2: Implement** the tab as a list of `ChannelMessage` rows with `content_type="mention"`, reusing the inbox thread UI. Add the tab to the X hub.
- [ ] **Step 3: Verify**

Run: `cd apps/web && npx tsc --noEmit && npx vitest run components/channels/x && npm run build`
Expected: all clean.

- [ ] **Step 4: Commit**

```bash
git add apps/web/components/channels/x/MentionsTab.tsx apps/web/app/dashboard/channels/x/page.tsx
git commit -m "feat(web): X mentions tab"
```

---

## Phase 4: Publishing Posts

### Task 23: Register the X publish adapter

**Files:**
- Modify: `services/api/app/modules/channels/publish/service.py`
- Create: `services/api/app/modules/channels/x/publish.py` (adapter class)
- Test: `services/api/tests/test_x_publish.py`

- [ ] **Step 1: Failing test**

```python
@pytest.mark.asyncio
async def test_the_x_destination_publishes_text_and_returns_the_post_id(monkeypatch):
    from app.modules.channels.publish import service
    adapter = service.provider_for("x")
    assert adapter is not None  # before: None
```

- [ ] **Step 2: Implement** an adapter matching the existing `MetaProviderAdapter` contract (`providers/base.py`): `publish(channel, body, db)` returns `{"post_id": ...}`. Register it:

```python
    providers = {
        "whatsapp": WhatsAppAdapter(),
        "facebook": FacebookAdapter(),
        "instagram": InstagramAdapter(),
        "x": XAdapter(),
    }
```

- [ ] **Step 3: Run**

Run: `cd services/api && python -m pytest tests/test_x_publish.py -q`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/channels/publish/service.py services/api/app/modules/channels/x/publish.py services/api/tests/test_x_publish.py
git commit -m "feat(x): publish adapter"
```

### Task 24: Media upload

**Files:**
- Modify: `services/api/app/modules/channels/x/client.py`
- Modify: `services/api/app/modules/channels/x/publish.py`
- Test: `services/api/tests/test_x_media.py`

- [ ] **Step 1: Failing tests**
  - image: `POST /2/media/upload` with `media_category=tweet_image` returns the id used in `media.media_ids`.
  - video: `initialize` → `append` (chunks) → `finalize` → `GET /2/media/upload` poll until `processing_info.state == "succeeded"`; a `failed` state raises `XError`.
  - an oversized image is rejected before any HTTP call (5 MB for `tweet_image`).
- [ ] **Step 2: Implement** `upload_image(client, data: bytes, mime: str) -> str` and `upload_video(client, path: str, mime: str) -> str`.
- [ ] **Step 3: DM media** uses `dm_image`/`dm_gif` categories and the same id in `attachments`.
- [ ] **Step 4: Run**

Run: `cd services/api && python -m pytest tests/test_x_media.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add services/api/app/modules/channels/x/client.py services/api/app/modules/channels/x/publish.py services/api/tests/test_x_media.py
git commit -m "feat(x): media upload for Posts and DMs"
```

### Task 25: Composer and scheduler destination

**Files:**
- Create: `apps/web/components/channels/x/PostComposer.tsx`
- Modify: `apps/web/app/dashboard/channels/publish/page.tsx` (add X when connected)
- Test: `apps/web/components/channels/x/PostComposer.test.tsx`

- [ ] **Step 1: Failing test**: the composer counts 280 characters, disables beyond the limit, shows media previews, and posts via the existing publish endpoint with `platform: "x"`.
- [ ] **Step 2: Implement** using the existing `FacebookPostComposer` as the pattern.
- [ ] **Step 3: Verify**

Run: `cd apps/web && npx tsc --noEmit && npx vitest run components/channels/x && npm run build`
Expected: all clean.

- [ ] **Step 4: Commit**

```bash
git add apps/web/components/channels/x/PostComposer.tsx apps/web/app/dashboard/channels/publish/page.tsx
git commit -m "feat(web): X post composer"
```

### Task 26: Delete and metrics

**Files:**
- Modify: `services/api/app/modules/channels/x/publish.py`
- Modify: `services/api/app/modules/channels/publish/service.py` (`delete_published_from_platform`)
- Test: `services/api/tests/test_x_publish.py`

- [ ] **Step 1: Failing tests**: `DELETE /2/tweets/:id` removes a published post; `GET /2/tweets/:id?tweet.fields=public_metrics` stores impressions/likes/replies.
- [ ] **Step 2: Implement** `delete_post` and `sync_post_metrics`, plus the UI delete action.
- [ ] **Step 3: Run**

Run: `cd services/api && python -m pytest tests/test_x_publish.py -q`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/channels/x/publish.py services/api/app/modules/channels/publish/service.py services/api/tests/test_x_publish.py
git commit -m "feat(x): delete and metrics for published posts"
```

---

## Phase 5: Profile and analytics

### Task 27: Profile sync

**Files:**
- Modify: `services/api/app/modules/channels/x/service.py`
- Create: `services/api/app/modules/channels/x/profile_worker.py`
- Test: `services/api/tests/test_x_profile.py`

- [ ] **Step 1: Failing test**: `GET /2/users/me` with `user.fields=id,name,username,description,profile_image_url,profile_banner_url,url,location,public_metrics,verified,verified_type,created_at` is stored in `channel.metadata_json` under `x_profile`, and a second sync updates it in place without creating a channel.
- [ ] **Step 2: Implement `sync_profile(db, channel, client)`** and call it at the end of `complete_connect` (Task 5) plus a daily worker refresh.
- [ ] **Step 3: Run**

Run: `cd services/api && python -m pytest tests/test_x_profile.py -q`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/channels/x/service.py services/api/app/modules/channels/x/profile_worker.py services/api/tests/test_x_profile.py
git commit -m "feat(x): sync account profile"
```

### Task 28: Profile is read-only in the UI

**Files:**
- Create: `apps/web/components/channels/x/ProfileTab.tsx`
- Modify: `apps/web/app/dashboard/channels/x/page.tsx`
- Test: `apps/web/components/channels/x/ProfileTab.test.tsx`

- [ ] **Step 1: Failing test**: the tab shows name, handle, bio, avatar, banner and follower count, and contains a link to `https://x.com/settings/profile`; it contains no input or save button.
- [ ] **Step 2: Implement** the read-only card. Add a short line: "Editing your X profile isn't available through X's API; open X settings."
- [ ] **Step 3: Verify**

Run: `cd apps/web && npx tsc --noEmit && npx vitest run components/channels/x && npm run build`
Expected: all clean.

- [ ] **Step 4: Commit**

```bash
git add apps/web/components/channels/x/ProfileTab.tsx apps/web/app/dashboard/channels/x/page.tsx
git commit -m "feat(web): read-only X profile tab"
```

### Task 29: Analytics import

**Files:**
- Create: `services/api/app/modules/channels/x/analytics_worker.py`
- Test: `services/api/tests/test_x_analytics.py`

- [ ] **Step 1: Failing test**: `GET /2/users/:id/tweets?tweet.fields=public_metrics,created_at&max_results=100` upserts one row per Post with impressions/likes/replies/reposts, and `GET /2/users/me` follower count is stored per day.
- [ ] **Step 2: Implement** the daily worker (owned-read pricing applies to your own posts/mentions), storing rows in the existing analytics tables if a generic post-metrics table exists; otherwise a small `XPostMetrics` table with a migration.
- [ ] **Step 3: Run**

Run: `cd services/api && python -m pytest tests/test_x_analytics.py -q`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add services/api/app/modules/channels/x/analytics_worker.py services/api/tests/test_x_analytics.py
git commit -m "feat(x): import post and follower metrics"
```

### Task 30: Integration documentation

**Files:**
- Create: `docs/security/x-integration.md`
- Modify: `docs/api/webhooks.md`, `docs/api/configuration.md`

- [ ] **Step 1: Document the invariants** (not "we fixed X"): token storage and refresh, state binding, signature/CRC verification, event idempotency, budget cap, rate limits, and the explicit coverage limits (legacy DMs vs X Chat, read-only profile).
- [ ] **Step 2: Replace the legacy X webhook section** in `docs/api/webhooks.md` (it still describes the OAuth 1.0a AAA flow) with the v2 flow: CRC, signature headers, `POST /2/webhooks`, XAA subscriptions.
- [ ] **Step 3: Commit**

```bash
git add docs/security/x-integration.md docs/api/webhooks.md docs/api/configuration.md
git commit -m "docs(x): integration invariants and webhook flow"
```

---

## Phase 6: X Chat (encrypted DMs) decision gate

### Task 31: Decide whether X Chat is required

X's new messaging stack (X Chat) is encrypted and delivered as `chat.received` / `chat.sent`, **not** `dm.received`. The legacy DM API may not see those messages at all (community reports of missing messages tied to encrypted X Chat). Do not pretend the DM integration covers them.

- [ ] **Step 1: Measure** on the production X account for two weeks: count `dm.received` events vs `chat.received` events (subscribe to both in staging, log only counts and event ids, never message text).
- [ ] **Step 2: Decide**
  - If `chat.received` is ~0 (legacy DMs only): stop; the DM integration is complete.
  - If encrypted chat is the majority: write a **separate plan** for X Chat. It needs the Chat API (`/2/chat/...` endpoints: conversation keys, send message, media upload) plus X's encryption SDK (Juicebox keys) and cannot be half-implemented. Scope it around read/send chat messages, not keys management.
- [ ] **Step 3: Record the decision** in `docs/security/x-integration.md` with the measured counts.

---

## Cross-cutting requirements

### Security invariants

- Verify `X-Twitter-Webhooks-Signature-OAuth2` (fallback: `X-Twitter-Webhooks-Signature`) over the **raw body** with `hmac.compare_digest`, before parsing JSON.
- The CRC endpoint validates the 48-char token shape and the request signature before signing anything.
- OAuth `state` is server-generated, hashed at rest, bound to a tenant, single-use and expiring (10 minutes). Never trust a tenant id from a query parameter.
- Tokens are encrypted with the existing channel encryption (`encrypt_token`); never log tokens, authorization codes, verifiers, or message text.
- The webhook handler is a fast path: persist + enqueue + 200 in under 10 seconds; all AI work happens in the worker.
- Dedupe by X `event_uuid` (unique index) and by `platform_message_id` (partial unique index); X retries and may duplicate deliveries.
- Cap the request body at 1 MB and rate-limit the webhook edge like the Meta ingress (`meta/webhooks/router.py:51-68`).
- No SSRF surface: the base URL is fixed (`https://api.x.com`); downloaded media goes through the existing media fetch guards.

### Cost guard

- Every billable call goes through `x_budget.charge(db, tenant_id, action)`; it reads a Redis day counter (`x:spend:<tenant>:<yyyy-mm-dd>`) and refuses when `X_DAILY_BUDGET_USD` is exceeded.
- Unit costs (USD) live in one dict: `dm_read 0.010`, `dm_create 0.015`, `post_create 0.015`, `post_create_with_url 0.200`, `media_metadata 0.005`, `dm_event_webhook 0.010`.
- A refused call is logged and shown in the admin as "X budget exhausted"; it never raises into the reply path.

### Observability

- Logs: `x.connect started/completed tenant=`, `x.webhook event=<type> uuid=`, `x.send ok dm_event=`, `x.rate_limited retry_after=`, `x.budget refused tenant=`.
- Metrics: `x_webhook_received_total{event_type}`, `x_webhook_signature_rejected_total`, `x_dm_sent_total`, `x_api_errors_total{status}`, `x_spend_usd_total`.
- Alerts: signature rejections > 1% of deliveries; token refresh failures for a channel; budget at 80%.

### Rollout

1. **Local** (`X_CONNECT_ENABLED=true`): connect a test account, exercise every phase against the real API with a small spend cap.
2. **Staging** (flag false in the deploy env): enable only after the X developer app is approved and a test account is available; keep a $5/day cap.
3. **Production**: enable per-tenant after two weeks of clean logs and a measured cost per conversation; start with one pilot tenant.

### Test matrix

| Layer | Tests | Command |
| - | - | - |
| OAuth/PKCE/tokens | `test_x_oauth.py` | `cd services/api && python -m pytest tests/test_x_oauth.py -q` |
| Webhooks/CRC/signatures | `test_x_webhooks.py` | `... tests/test_x_webhooks.py -q` |
| Normalizer | `test_x_normalizer.py` | `... tests/test_x_normalizer.py -q` |
| Subscriptions | `test_x_activity.py` | `... tests/test_x_activity.py -q` |
| Worker/ingest | `test_x_events_worker.py` | `... tests/test_x_events_worker.py -q` |
| Send/consumer | `test_x_send.py`, `test_x_consumer.py` | `... tests/test_x_send.py tests/test_x_consumer.py -q` |
| Polling | `test_x_poll_worker.py` | `... tests/test_x_poll_worker.py -q` |
| Publish/media | `test_x_publish.py`, `test_x_media.py` | `... tests/test_x_publish.py tests/test_x_media.py -q` |
| Web UI | component tests | `cd apps/web && npx tsc --noEmit && npx vitest run components/channels/x && npm run build` |

Run the full backend suite once at the end of each phase that touches shared models or the reply path (`python -m pytest -q`), per AGENTS.md.

### Risks and open questions

- **Encrypted DM coverage** is unknown until measured (Phase 6). This is the biggest product risk.
- **Cost per conversation** is real: each inbound DM plus each reply costs at least $0.025 in X fees before LLM costs. The budget guard is mandatory.
- **DM rate limits** (15/15 min/user) cap throughput per connected account; a busy account needs queueing, not retries.
- **Dev webhook testing** needs a public HTTPS URL without a port; use `xurl webhook start` or a tunnel, never a `:8000` URL.
- **Quote posts** are Enterprise-only; the composer must not offer them on self-serve.
- **Profile writes** are impossible on X API v2; do not promise them.
- **X Chat encryption SDK** is a separate dependency decision if Phase 6 goes ahead.

### References

- X API docs index: `https://docs.x.com/llms.txt`
- OAuth 2.0 PKCE: `https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code`
- DMs: `https://docs.x.com/x-api/direct-messages/manage/introduction`, `https://docs.x.com/x-api/direct-messages/lookup/introduction`
- Activity API: `https://docs.x.com/x-api/activity/introduction`, `https://docs.x.com/x-api/activity/event-payloads`
- Webhooks: `https://docs.x.com/x-api/webhooks/introduction`, `https://docs.x.com/x-api/webhooks/quickstart`
- Posts: `https://docs.x.com/x-api/posts/create-post`
- Media: `https://docs.x.com/x-api/media/upload-media`
- Pricing: `https://docs.x.com/x-api/getting-started/pricing`
- Rate limits: `https://docs.x.com/x-api/fundamentals/rate-limits`
- Repo notes: `docs/integrations/api-profile-banner-support.md`, `docs/api/webhooks.md`, `docs/security/authorization.md`










