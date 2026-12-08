"""RAG database sources: the SSRF guard covers the address that is dialled.

2026-12-08 audit H-7: the hostname was only checked at validation, the driver
re-resolved it at connect time (DNS rebinding), and the retrieval path called
the drivers with no check at all.
"""
import sys
import types

import pytest

from app.modules.rag import connectors


def _cfg(host: str = "db.example.com") -> connectors.DbConfig:
    return connectors.DbConfig(
        db_type="postgres", host=host, port=5432,
        database="d", username="u", password="p",
    )


@pytest.mark.parametrize("host", [
    "127.0.0.1", "10.0.0.5", "169.254.169.254", "localhost", "::1", "",
])
def test_non_public_targets_are_rejected(host):
    with pytest.raises(ValueError):
        connectors._connect_host(_cfg(host))


def test_a_public_literal_is_returned_unchanged():
    assert connectors._connect_host(_cfg("8.8.8.8")) == "8.8.8.8"


def test_a_hostname_is_pinned_to_its_validated_answer(monkeypatch):
    monkeypatch.setattr(
        "app.core.http.resolve_public_ips", lambda host: ["93.184.216.34"]
    )

    assert connectors._connect_host(_cfg("rebind.example")) == "93.184.216.34"


def test_private_hosts_stay_allowed_when_explicitly_enabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "RAG_DB_ALLOW_PRIVATE_HOSTS", True)

    assert connectors._connect_host(_cfg("127.0.0.1")) == "127.0.0.1"


@pytest.mark.asyncio
async def test_the_driver_dials_the_pinned_ip_not_the_hostname(monkeypatch):
    """The retrieval path uses _fetch directly, so the pin must live in the
    driver: whatever resolved the name cannot be asked again."""
    seen: dict = {}

    class _Txn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Conn:
        def transaction(self, *, readonly=False):
            return _Txn()

        async def fetch(self, sql, *args):
            return []

        async def close(self):
            return None

    async def _connect(**kwargs):
        seen.update(kwargs)
        return _Conn()

    monkeypatch.setitem(sys.modules, "asyncpg", types.SimpleNamespace(connect=_connect))
    monkeypatch.setattr(connectors, "_connect_host", lambda cfg: "93.184.216.34")

    await connectors._fetch(_cfg("rebind.example"), "SELECT 1")

    assert seen["host"] == "93.184.216.34"
    assert seen["host"] != "rebind.example"
