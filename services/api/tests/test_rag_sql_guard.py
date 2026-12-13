"""The RAG database-source SQL guard: allowlist shape + read-only transaction.

2026-12-08 audit (AI safety): the guard was a keyword denylist, so a
model-generated statement could still create a table (SELECT INTO), advance a
sequence, read server files, or write files on MySQL. The validator now also
rejects those shapes, and the query runs inside a READ ONLY transaction that
the database itself enforces.
"""
import sys
import types

import pytest

from app.modules.rag import connectors


def _cfg(db_type: str = "postgres") -> connectors.DbConfig:
    return connectors.DbConfig(
        db_type=db_type, host="8.8.8.8", port=5432,
        database="d", username="u", password="p",
    )


@pytest.mark.parametrize("sql", [
    "SELECT * INTO stolen FROM users",
    "WITH x AS (SELECT 1) SELECT * INTO stolen FROM x",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT pg_catalog.pg_read_binary_file('/srv/secret')",
    "SELECT lo_import('/etc/passwd')",
    "SELECT nextval('orders_id_seq')",
    "SELECT setval('orders_id_seq', 1)",
    "SELECT pg_sleep(10)",
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity",
    "SELECT set_config('search_path', 'evil', false)",
    "SELECT dblink('host=internal', 'select 1')",
    "SELECT * FROM t INTO OUTFILE '/tmp/x'",
    "SELECT LOAD_FILE('/etc/passwd')",
    "SELECT SLEEP(10)",
    "SELECT BENCHMARK(1000000, MD5('x'))",
])
def test_escape_and_write_shapes_are_rejected(sql):
    with pytest.raises(ValueError):
        connectors.validate_readonly_sql(sql, 100)


def test_a_plain_select_is_allowed_and_limited():
    assert connectors.validate_readonly_sql("SELECT id FROM t", 50) == (
        "SELECT id FROM t LIMIT 50"
    )


class _Txn:
    def __init__(self, log):
        self.log = log

    async def __aenter__(self):
        self.log.append("begin")
        return self

    async def __aexit__(self, *exc):
        self.log.append("end")
        return False


class _PgConn:
    def __init__(self):
        self.log: list[str] = []

    def transaction(self, *, readonly=False):
        self.log.append(f"readonly={readonly}")
        return _Txn(self.log)

    async def fetch(self, sql, *args):
        self.log.append("fetch")
        return []

    async def close(self):
        self.log.append("close")


@pytest.mark.asyncio
async def test_the_pg_driver_runs_inside_a_read_only_transaction(monkeypatch):
    conn = _PgConn()

    async def _connect(**kwargs):
        return conn

    monkeypatch.setitem(sys.modules, "asyncpg", types.SimpleNamespace(connect=_connect))
    monkeypatch.setattr(connectors, "_connect_host", lambda cfg: "8.8.8.8")

    await connectors._fetch(_cfg("postgres"), "SELECT 1 LIMIT 1")

    # The database enforces READ ONLY, and the query is inside it.
    assert conn.log == ["readonly=True", "begin", "fetch", "end", "close"]


class _Cursor:
    def __init__(self, log):
        self.log = log

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, sql, args=None):
        self.log.append(("execute", sql))
        self.description = None

    async def fetchall(self):
        return []


class _MyConn:
    def __init__(self):
        self.log: list = []

    def cursor(self):
        return _Cursor(self.log)

    async def rollback(self):
        self.log.append("rollback")

    def close(self):
        self.log.append("close")


@pytest.mark.asyncio
async def test_the_mysql_driver_starts_a_read_only_transaction(monkeypatch):
    conn = _MyConn()

    async def _connect(**kwargs):
        return conn

    monkeypatch.setitem(sys.modules, "aiomysql", types.SimpleNamespace(connect=_connect))
    monkeypatch.setattr(connectors, "_connect_host", lambda cfg: "8.8.8.8")

    await connectors._fetch(_cfg("mysql"), "SELECT 1 LIMIT 1")

    assert ("execute", "START TRANSACTION READ ONLY") in conn.log
    assert "rollback" in conn.log  # never committed
