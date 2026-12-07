"""The X API client: auth header, error mapping, rate-limit signal."""
import pytest

from app.modules.channels.x.client import XClient, XError, XRateLimited


class _Resp:
    def __init__(self, status: int, payload, headers: dict | None = None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class _Http:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple] = []

    async def get(self, url, *, params=None, headers=None):
        self.calls.append(("GET", url, params, headers))
        return self.responses.pop(0)

    async def post(self, url, *, json=None, headers=None):
        self.calls.append(("POST", url, json, headers))
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_get_me_sends_the_token_and_unwraps_data():
    http = _Http([_Resp(200, {"data": {"id": "1", "username": "acme"}})])
    client = XClient(access_token="at", http=http)

    me = await client.get_me()

    assert me == {"id": "1", "username": "acme"}
    assert http.calls[0][3] == {"Authorization": "Bearer at"}
    assert http.calls[0][1].endswith("/users/me")
    assert "user.fields" in http.calls[0][2]


@pytest.mark.asyncio
async def test_429_carries_retry_after():
    http = _Http([_Resp(429, {}, {"retry-after": "42"})])
    with pytest.raises(XRateLimited) as err:
        await XClient(access_token="at", http=http).get_me()
    assert err.value.retry_after == 42


@pytest.mark.asyncio
async def test_error_status_keeps_the_status_and_detail():
    http = _Http([_Resp(403, {"title": "Forbidden", "detail": "no scope"})])
    with pytest.raises(XError) as err:
        await XClient(access_token="at", http=http).get_me()
    assert err.value.status == 403
    assert "no scope" in err.value.detail
