"""Pytest configuration for the Sayvors API test suite.

Uses a temporary SQLite file per xdist worker with the same SQLAlchemy models,
so tests exercise the real endpoints and aggregation code without a live
Postgres or Kafka. The app lifespan (Kafka/Redis workers) is replaced with a
no-op so the test client starts instantly.
"""
import atexit
import os
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone

# Reply endpoints call the LLM on the real path; mock mode returns canned
# drafts so the workflow is testable without an API key.
os.environ.setdefault("GOOGLE_REVIEWS_MOCK", "true")
# TestClient sends Host: testclient — allow it through TrustedHostMiddleware.
os.environ.setdefault("ALLOWED_HOSTS", '["localhost", "127.0.0.1", "testclient"]')
# Gates the in-code test bypasses (rate limits, LLM calls). Prod code checks
# settings.TESTING — never sys.modules probing — so an import accident in the
# deployed image cannot disarm security controls.
os.environ.setdefault("TESTING", "true")
# TestClient speaks plain http: a Secure cookie is stored but never replayed,
# which silently broke every test that depends on a cookie round-trip (OAuth
# browser binding, session cookies) on CI, where no .env lowers the default.
os.environ.setdefault("COOKIE_SECURE", "false")

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

from app.database import Base
from app.main import app as fastapi_app


@compiles(JSONB, "sqlite")
def _render_jsonb_as_json_on_sqlite(type_, compiler, **kw):
    """Let the in-memory SQLite test engine create the billing tables.

    The launch plans model the feature matrix as Postgres JSONB, and SQLite
    has no JSONB renderer — so ``Base.metadata.create_all`` crashed on the
    ``plans`` table and every test using the db/client fixture errored at
    setup, locally and in CI. JSONB's portable shape is plain JSON (TEXT
    affinity), which is exactly what SQLite stores. Test harness only:
    production runs Postgres and never takes this path.
    """
    return "JSON"
from app.modules.users.models import User
from app.modules.channels.models import AutoReplyConfig, Channel
from app.modules.analytics.models import LocationDailyMetric, ReviewInsight
from app.modules.outbox.models import EventOutbox
from app.modules.admin import models as admin_models  # noqa: F401

# Each xdist worker owns a temporary SQLite file. Using a real file (instead
# of StaticPool + one in-memory connection) lets concurrent sessions open
# separate connections to the same database, so a leaked/GC'd session can only
# lose its own connection instead of killing every other session, and there is
# no shared-cache table locking. WAL lets readers continue while one session
# writes; busy_timeout covers short writer contention.
_TEST_SQLITE_PATH = os.path.join(
    tempfile.gettempdir(), f"sayvors_test_{os.getpid()}.sqlite3"
)


def _remove_test_sqlite_files() -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.remove(_TEST_SQLITE_PATH + suffix)
        except FileNotFoundError:
            pass
        except OSError:
            pass


_remove_test_sqlite_files()
atexit.register(_remove_test_sqlite_files)
TEST_ENGINE = create_async_engine(
    URL.create("sqlite+aiosqlite", database=_TEST_SQLITE_PATH),
    pool_size=5,
    max_overflow=15,
    connect_args={"check_same_thread": False, "timeout": 30},
    echo=False,
)


@event.listens_for(TEST_ENGINE.sync_engine, "connect")
def _sqlite_test_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        # Test database only: every commit is durable enough for assertions,
        # and skipping fsync makes the per-test schema reset fast on CI disks.
        cursor.execute("PRAGMA synchronous=OFF")
        cursor.execute("PRAGMA busy_timeout=30000")
    finally:
        cursor.close()


TEST_SESSION = async_sessionmaker(TEST_ENGINE, class_=AsyncSession, expire_on_commit=False)

# Modules that do `from app.database import async_session` at import time bind
# the production (Postgres) factory before this module runs. Left bound, their
# background writes (outbox, auth events, heartbeats) reach CI's Postgres from
# a per-test event loop: asyncpg connections get cancelled across loops
# (`Connection._cancel` never awaited) and a worker can hang at exit. Rebind
# every such module-level binding to the per-worker SQLite session factory.
import sys as _sys

_app_database = _sys.modules.get("app.database")
if _app_database is not None:
    _PROD_ASYNC_SESSION = getattr(_app_database, "async_session", None)
    if _PROD_ASYNC_SESSION is not None and _PROD_ASYNC_SESSION is not TEST_SESSION:
        _app_database.async_session = TEST_SESSION
        for _mod in list(_sys.modules.values()):
            _mod_name = getattr(_mod, "__name__", "")
            if _mod is None or not _mod_name.startswith("app"):
                continue
            for _attr, _value in list(vars(_mod).items()):
                if _value is _PROD_ASYNC_SESSION:
                    setattr(_mod, _attr, TEST_SESSION)
_schema_initialized = False

_EXPECTED_SQLITE_TABLES = set(Base.metadata.tables)
_SQLITE_INTERNAL_TABLES = {"sqlite_sequence", "sqlite_stat1"}


@pytest.fixture(autouse=True)
def _hermetic_storage(monkeypatch):
    """Keep tests on the local storage backend even when dev .env sets GCS.

    A developer's ``services/api/.env`` normally configures real GCS buckets
    for local testing; tests must never hit those buckets. Individual tests
    that need GCS selection set the bucket fields themselves via monkeypatch
    after this fixture runs.
    """
    from app.config import settings

    for field in (
        "GCS_PUBLIC_BUCKET",
        "GCS_PRIVATE_BUCKET",
        "GCS_ARCHIVE_BUCKET",
        "GCS_BACKUP_BUCKET",
    ):
        monkeypatch.setattr(settings, field, "", raising=False)
    monkeypatch.delenv("GCS_BACKUP_BUCKET", raising=False)


@pytest.fixture(autouse=True)
def _test_billing_sessions(monkeypatch):
    """Point background billing/metering writes at the in-memory test DB.

    Both modules own their own session factory because they run outside the
    request session (fire-and-forget usage, wallet locks). Without this every
    test would write usage events to the dev Postgres database.
    """
    from app.modules.billing import entitlements, ledger
    from app.modules.llm import usage

    monkeypatch.setattr(entitlements, "_session_factory", TEST_SESSION, raising=False)
    monkeypatch.setattr(ledger, "_session_factory", TEST_SESSION, raising=False)
    monkeypatch.setattr(usage, "_session_factory", TEST_SESSION, raising=False)
    from app.modules.billing import pricing

    monkeypatch.setattr(pricing, "_session_factory", TEST_SESSION, raising=False)
    from app.modules.admin import backup as admin_backup

    monkeypatch.setattr(admin_backup, "_session_factory", TEST_SESSION, raising=False)
    # Per-review tasks in the Google Reviews worker open their own sessions
    # so the channel session is never shared across concurrent tasks. Point
    # that factory at the same in-memory engine as every other fixture.
    # The MCP streamable-HTTP session manager is a process singleton whose
    # SDK guard forbids entering run() twice. Tests get a fresh event loop per
    # test and two modules enter the lifespan; after run() exits all runtime
    # state is cleared, so reset the guard for the next test.
    try:
        from app.modules.mcp_server.instance import mcp as mcp_instance

        mcp_manager = mcp_instance.session_manager
        if getattr(mcp_manager, "_has_started", False):
            mcp_manager._has_started = False
    except Exception:  # noqa: BLE001 - manager may not be built yet
        pass

    from app.modules.channels import reviews_worker

    monkeypatch.setattr(reviews_worker, "_session_factory", TEST_SESSION, raising=False)
    # The benchmark scraper is a worker loop too. Its pass opens its own
    # session, so without this a test calling `refresh_due_places` would read
    # and write the dev Postgres database instead of the in-memory fixtures.
    from app.modules.benchmark import scraper as benchmark_scraper

    monkeypatch.setattr(benchmark_scraper, "async_session", TEST_SESSION, raising=False)
    # Dynamic `from ...database import async_session` callers (heartbeats,
    # background tasks) otherwise reach the CI Postgres service instead of the
    # per-worker SQLite file, so their claims never match test rows.
    monkeypatch.setattr("app.database.async_session", TEST_SESSION, raising=False)
    # SQLite's StaticPool gives every session the same physical connection, so
    # genuinely concurrent review sessions would block each other here. Real
    # Postgres sessions are safe and are what production uses. The concurrency
    # tests inject a fake session and raise the cap explicitly.
    monkeypatch.setattr(reviews_worker, "REVIEW_CONCURRENCY", 1, raising=False)


@asynccontextmanager
async def _noop_lifespan(_app):
    yield


def _disable_lifespan(app) -> None:
    """Stop the production lifespan from running in tests.

    Setting ``app.lifespan`` alone is NOT enough. FastAPI builds
    ``app.router.lifespan_context`` at construction time by merging the
    router's own lifespan with the app's, so that merge already captured
    the real one — replacing the attribute afterwards never reached the
    router.

    The real lifespan warms the PRODUCTION Postgres pool, so every test
    using the ``client`` fixture was opening a connection to the dev
    database. The pool's connection terminator then raced the event
    loop closing, which surfaced as a flaky teardown error ("Event loop
    is closed") and made the suite minutes slower.

    The router's context is what actually runs, so that is what has to
    be replaced.
    """
    app.lifespan = _noop_lifespan
    app.router.lifespan_context = _noop_lifespan


# The production lifespan spins up Kafka/Redis workers — skip it in tests.
_disable_lifespan(fastapi_app)


@pytest_asyncio.fixture
async def engine():
    global _schema_initialized
    # Close every pooled connection before the next test's fresh event loop
    # starts; nothing from the previous test can keep a transaction or a
    # half-used aiosqlite connection alive across tests.
    await TEST_ENGINE.dispose()
    async with TEST_ENGINE.begin() as conn:
        if not _schema_initialized:
            await conn.run_sync(Base.metadata.create_all)
            _schema_initialized = True
        else:
            def _reset_schema(sync_conn) -> None:
                existing = set(
                    sync_conn.execute(
                        text(
                            "SELECT name FROM sqlite_master "
                            "WHERE type = 'table'"
                        )
                    ).scalars()
                ) - _SQLITE_INTERNAL_TABLES
                if existing != _EXPECTED_SQLITE_TABLES:
                    # A test deliberately dropped/added a table (or a prior
                    # failure corrupted the schema); rebuild it from scratch.
                    Base.metadata.drop_all(sync_conn)
                    Base.metadata.create_all(sync_conn)
                    return
                for table_name in _EXPECTED_SQLITE_TABLES:
                    sync_conn.execute(
                        text(f'DELETE FROM "{table_name}"')
                    )
                try:
                    sync_conn.execute(text("DELETE FROM sqlite_sequence"))
                except Exception:  # table absent when no AUTOINCREMENT exists
                    pass
            await conn.run_sync(_reset_schema)
    # Seed the launch plans so entitlements lookups (which fall back to the
    # free-trial plan when a tenant has no subscription) resolve in tests,
    # mirroring the migration seed in production.
    async with TEST_SESSION() as session:
        from app.modules.billing.models import Plan

        session.add_all([
            Plan(
                id="test-plan-free-trial",
                slug="free-trial",
                name="Free Trial",
                description="test seed",
                price_cents=0,
                included_credit_cents=1000,
                max_channels=None,
                max_messages_per_month=1000,
                features={
                    "channels": True, "messaging": True,
                    "ai_replies": True, "posts": True, "media": True, "reviews": True,
                    "benchmarking": True, "benchmark_external": True,
                    # New plan-alignment gates default on for the test tenant;
                    # individual gate tests toggle them off on the plan row.
                    "reports": True, "employee_mentions": True,
                    "social_inbox": True, "review_requests": True,
                    "guard": True, "brand_protection": True,
                    "integrations_api": True,
                    "scheduling": True, "verifications": True,
                    "bulk_edit_csv": True, "ticket_assignment": True,
                    "databank": True, "leads": True,
                },
                is_active=True,
                is_public=False,
                sort_order=0,
            ),
            Plan(
                id="test-plan-pro",
                slug="pro",
                name="Pro",
                description="test seed",
                price_cents=10000,
                included_credit_cents=10000,
                max_channels=5,
                max_messages_per_month=25000,
                features={
                    "channels": True, "messaging": True,
                    "ai_replies": True, "posts": True, "media": True, "reviews": True,
                    "benchmarking": True, "benchmark_external": True,
                    "analytics": True, "automation": True,
                    "reports": True, "employee_mentions": True,
                    "social_inbox": True, "review_requests": True,
                    "guard": True, "brand_protection": True,
                    "integrations_api": True,
                },
                is_active=True,
                is_public=False,
                sort_order=2,
            ),
        ])
        await session.commit()
    # The ASR engine config is cached per process for 30s. Each test owns a
    # fresh database, so a cached row from the previous test must never leak
    # into this one (it would look like a real configuration).
    from app.modules.stt.config import invalidate_asr_cache

    invalidate_asr_cache()
    yield
    invalidate_asr_cache()
    from app.modules.billing.pricing import invalidate as invalidate_pricing

    invalidate_pricing()
    await TEST_ENGINE.dispose()


@pytest_asyncio.fixture
async def db(engine):
    async with TEST_SESSION() as session:
        # The admin login lockout counter lives in the shared local Redis and
        # survives between test runs, so a lockout tripped by one run failed
        # every later admin-login test (429). Each test deserves a clean
        # counter; the lockout test registers its own failures on purpose.
        try:
            from app.modules.admin.router import _ADMIN_FAIL_PREFIX
            from app.modules.redis.client import get_redis

            redis = await get_redis()
            stale = [key async for key in redis.scan_iter(f"{_ADMIN_FAIL_PREFIX}*")]
            if stale:
                await redis.delete(*stale)
        except Exception:  # noqa: BLE001 - no Redis means no shared lockout state
            pass
        # The Google Reviews worker gives each review its own session in
        # production (Postgres). In tests we hand it the fixture session:
        # otherwise assertions on `db` cannot see rows another session
        # committed, and SQLite's StaticPool cannot host two transactions.
        # REVIEW_CONCURRENCY is forced to 1 by the autouse fixture, so no two
        # review tasks ever hold this session at once.
        from app.modules.channels import reviews_worker

        class _Borrowed:
            def __init__(self, real):
                self._real = real

            async def __aenter__(self):
                return self._real

            async def __aexit__(self, *exc):
                return False

        original_factory = reviews_worker._session_factory
        reviews_worker._session_factory = lambda: _Borrowed(session)
        try:
            yield session
        finally:
            reviews_worker._session_factory = original_factory


@pytest.fixture
def user_id():
    return "test-user-0000-0000-0000-000000000001"


@pytest.fixture
def other_user_id():
    """A second account, for checking rows never leak across users."""
    return "test-user-0000-0000-0000-000000000002"


@pytest_asyncio.fixture
async def channel_id(db, user_id):
    channel = Channel(
        id="test-channel-0000-0000-0000-000000000001",
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="demo-acc-123",
        display_name="Test Burgers",
        status="active",
        metadata_json='{"location_id": "demo-loc-456", "account_id": "demo-acc-123"}',
    )
    db.add(channel)
    await db.commit()
    return channel.id


@pytest_asyncio.fixture
async def config_id(db, channel_id):
    # approval_mode defaults to "approval" (SEC-H2 / launch blocker 04: AI
    # never auto-posts to Google without the merchant opting in). This fixture
    # represents an opted-in tenant so the auto-post paths are exercised;
    # tests that cover the approval gate set it back to "approval" explicitly.
    config = AutoReplyConfig(
        id="test-config-0000-0000-0000-000000000001",
        channel_id=channel_id,
        enabled=True,
        tone="friendly",
        min_rating_auto=4,
        model="openai:gpt-4o-mini",
        approval_mode="auto",
    )
    db.add(config)
    await db.commit()
    return config.id


def _override_get_db():
    async def _dep():
        async with TEST_SESSION() as session:
            yield session

    return _dep


def _override_user(user_id):
    from app.modules.users.models import User as _User

    async def _dep():
        return _User(
            id=user_id,
            email="test@sayvors.com",
            first_name="Test",
            last_name="User",
            password_hash="x",
            onboarded=True,
        )

    return _dep


# The production TrustedHostMiddleware blocks TestClient's host
# ("testclient"). A local .env can override ALLOWED_HOSTS via
# pydantic-settings, so patch the class itself (it is pure ASGI —
# it has no `dispatch`; instances are built lazily from this class).
# NOTE: this must run at module level — the middleware stack is built
# on the first request, after this import-time patch is in place.
try:
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    _orig_trusted_host_init = TrustedHostMiddleware.__init__

    def _permissive_init(self, app, allowed_hosts=None, www_redirect=True):
        _orig_trusted_host_init(self, app, ["*"], www_redirect)

    TrustedHostMiddleware.__init__ = _permissive_init  # noqa: E402
except Exception:
    pass


# Replace production lifespan with a no-op so Kafka/Redis/DB warmup and
# background workers don't interfere with the in-memory test DB.
from contextlib import asynccontextmanager


@asynccontextmanager
async def _noop_lifespan(_app):
    yield


fastapi_app = __import__("app.main", fromlist=["app"]).app

_disable_lifespan(fastapi_app)  # noqa: E402


@pytest_asyncio.fixture
async def client(user_id, engine):
    from fastapi.testclient import TestClient

    fastapi_app.dependency_overrides.clear()
    fastapi_app.dependency_overrides[__import__("app.core.deps", fromlist=["get_db"]).get_db] = _override_get_db()
    fastapi_app.dependency_overrides[__import__("app.core.deps", fromlist=["get_current_user"]).get_current_user] = _override_user(user_id)

    with TestClient(fastapi_app, raise_server_exceptions=False) as c:
        # CSRF middleware requires a matching cookie + header on mutating requests
        c.cookies.set("csrf_token", "test")
        c.headers["x-csrf-token"] = "test"
        # TrustedHostMiddleware blocks TestClient's host ("testclient").
        # Allow it by patching the middleware instance directly.
        for mw in getattr(fastapi_app, "user_middleware", []):
            allowed_hosts = getattr(mw, "allowed_hosts", None)
            if allowed_hosts is not None:
                if isinstance(allowed_hosts, list):
                    allowed_hosts.extend(["testclient"])
                else:
                    try:
                        mw.allowed_hosts = list(allowed_hosts) + ["testclient"]
                    except Exception:
                        pass
        try:
            yield c
        finally:
            # get_redis() caches a client bound to the loop that created it.
            # TestClient runs the app on its own portal loop, while pytest's
            # test body runs on another. Closing the cached client from the
            # wrong loop later leaves cancellation tasks behind and makes
            # TestClient shutdown fail under xdist. Close it here, while the
            # portal loop that owns it is still alive.
            try:
                from app.modules.redis.client import close_redis

                c.portal.call(close_redis)
            except Exception:  # noqa: BLE001, S110 - never mask the test result
                pass

    fastapi_app.dependency_overrides.clear()