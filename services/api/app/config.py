from pydantic_settings import BaseSettings
from pydantic import field_validator


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/sayvors"
    DATABASE_READER_URL: str = ""  # empty = reads also hit DATABASE_URL (no replica yet)
    DB_POOL_MODE: str = "session"  # session | transaction — PgBouncer pool mode
    # AsyncPG pool: workers hold sessions across network calls (Google,
    # Groq), so size generously and fail fast instead of hanging forever.
    DB_POOL_SIZE: int = 5
    DB_POOL_MAX_OVERFLOW: int = 5
    DB_POOL_TIMEOUT_SECONDS: int = 30
    DB_STATEMENT_TIMEOUT_MS: int = 30000  # 30s — kills runaway queries
    DB_IDLE_IN_TX_TIMEOUT_MS: int = 60000  # 60s — kills stuck transactions
    # A query waiting on a row lock is holding a pool connection the whole
    # time. At 1M tenants the hot rows (wallet, jobs, thread counters) are
    # contended, so fail the wait fast and let the caller retry instead of
    # pinning a connection for the full statement timeout.
    DB_LOCK_TIMEOUT_MS: int = 5000  # 5s

    @field_validator("DB_POOL_MODE")
    @classmethod
    def _validate_db_pool_mode(cls, value: str) -> str:
        mode = value.strip().lower()
        if mode not in {"session", "transaction"}:
            raise ValueError("DB_POOL_MODE must be 'session' or 'transaction'")
        return mode
    JWT_SECRET: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    # 12-hour login session. The access token and the rotating refresh token
    # share the same lifetime, so a user who stops using the app must sign in
    # again after 12 hours. A refresh before then rolls both forward.
    JWT_ACCESS_EXPIRATION_MINUTES: int = 60 * 12
    JWT_REFRESH_EXPIRATION_HOURS: int = 12
    # "production" arms the fail-closed startup validation below.
    ENVIRONMENT: str = "development"
    VERSION: str = "0.1.0"
    GLITCHTIP_DSN: str = ""
    GLITCHTIP_SECRET_KEY: str = ""
    # Internal Alertmanager webhook auth and where ops alerts are mailed.
    # Empty secret disables the receiver (503) rather than accepting anon.
    ALERT_WEBHOOK_SECRET: str = ""
    # Shared HMAC secret for POST /webhooks/sayvors-audit. Empty skips the
    # signature check (timestamp freshness still enforced) for local setup.
    AUDIT_WEBHOOK_SECRET: str = ""
    # Audit worker: claims received/failed audit_requests in bounded batches,
    # collects public GBP facts, renders/stores a PDF and queues the email.
    AUDIT_WORKER_ENABLED: bool = True
    AUDIT_WORKER_TICK_SECONDS: int = 20
    AUDIT_BATCH_SIZE: int = 20
    AUDIT_CONCURRENCY: int = 2
    AUDIT_MAX_ATTEMPTS: int = 3
    AUDIT_RETRY_BACKOFF_SECONDS: int = 300
    AUDIT_LEASE_SECONDS: int = 600
    AUDIT_REPORT_MAX_BYTES: int = 10 * 1024 * 1024
    OPS_ALERT_EMAIL: str = ""
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]
    # Optional regex for rotating dev-tunnel origins (e.g. free-tier ngrok
    # gives the frontend a new subdomain on every restart). Starlette echoes
    # the actual origin for regex matches, so credentials still work.
    CORS_ORIGIN_REGEX: str | None = None
    # Queue/poll workers (WhatsApp AI replies, reviews auto-reply, syncs,
    # publishers, Kafka consumers, outbox drainer) run inside the API process
    # when true — the dev default so one uvicorn process is self-sufficient.
    # The worker deployment (docker-compose worker service, `python -m
    # app.workers`) sets this false on the api so HTTP traffic can never
    # delay message replies.
    RUN_BACKGROUND_WORKERS: bool = True
    # Comma-separated job lane allowlist for the worker process. Empty = all
    # lanes. Lets a single lane be scaled independently (e.g. JOB_LANES=realtime
    # on a dedicated replica) without running every lane. Unknown names fail fast.
    JOB_LANES: str = ""
    # Comma-separated worker-loop allowlist for `python -m app.workers`.
    # Empty = every registered loop. Read through Settings so it works from
    # .env locally as well as from Docker env_file in production. Include
    # connect-import when selecting loops explicitly.
    WORKER_LOOPS: str = ""
    # Independent Kafka consumer slots the meta-events worker runs inside one
    # process. Each slot owns its assigned partitions sequentially, so
    # per-partition ordering is unchanged while different partitions process
    # concurrently. Keep total slots across replicas <= meta-events partitions.
    META_EVENTS_CONSUMER_CONCURRENCY: int = 4
    # Per-lane in-flight caps. Bulk carries review-request sends (provider
    # I/O), so it defaults above the old serialized value; raise it on a
    # dedicated worker replica, not on the latency-critical API process.
    JOBS_REALTIME_CONCURRENCY: int = 8
    JOBS_PUBLISHING_CONCURRENCY: int = 4
    JOBS_MEDIA_CONCURRENCY: int = 2
    JOBS_BULK_CONCURRENCY: int = 4
    REDIS_URL: str = "redis://localhost:6379/0"
    # Optional TLS for managed Redis (Memorystore with in-transit encryption,
    # ElastiCache with TLS). Only consulted when REDIS_URL uses the rediss://
    # scheme; ignored for plain redis://. "required" verifies the server cert
    # (needs REDIS_SSL_CA_CERTS for Memorystore's CA), "none" skips
    # verification (convenient, less safe), "optional" verifies if presented.
    REDIS_SSL_CERT_REQS: str = "required"
    REDIS_SSL_CA_CERTS: str = ""  # path to CA bundle; empty = system default
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"
    # ── Managed Kafka (MSK / Confluent Cloud / Google Managed Kafka) ──
    # Defaults reproduce the current self-hosted plaintext setup byte-for-byte,
    # so local dev and existing deployments are unaffected. Flip these when
    # pointing at a managed cluster.
    KAFKA_SECURITY_PROTOCOL: str = "PLAINTEXT"  # PLAINTEXT | SASL_PLAINTEXT | SASL_SSL | SSL
    KAFKA_SASL_MECHANISM: str = ""  # PLAIN | SCRAM-SHA-256 | SCRAM-SHA-512 (empty = none)
    KAFKA_SASL_USERNAME: str = ""
    KAFKA_SASL_PASSWORD: str = ""
    KAFKA_SSL_CA_CERTS: str = ""  # path to CA bundle
    KAFKA_SSL_CERTFILE: str = ""  # client cert (mTLS)
    KAFKA_SSL_KEYFILE: str = ""  # client key (mTLS)
    KAFKA_REPLICATION_FACTOR: int = 1  # managed brokers usually require >= 2/3
    KAFKA_PROVISION_TOPICS: bool = True  # auto-create topics; set false on managed brokers that block it
    KAFKA_MAX_POLL_INTERVAL_MS: int = 900000
    # Phase 2 rollout gate: key meta-events Kafka records by conversation
    # (provider + asset + hashed participant) instead of connection/tenant so
    # one busy number spreads across partitions while one conversation stays
    # ordered. Keep false until pre-change outbox/Kafka backlog for
    # meta-events has drained, then enable and restart the outbox workers.
    OUTBOX_META_CONVERSATION_KEYING: bool = False
    # pgvector-backed semantic search. None = auto: on in production, off
    # everywhere else so a development database without the pgvector
    # extension still boots and can run the whole migration chain. Set it
    # explicitly to force the behaviour in either direction.
    EMBEDDINGS_ENABLED: bool | None = None

    # ── Auth security ────────────────────────────────────
    MAX_LOGIN_ATTEMPTS: int = 5
    LOCKOUT_MINUTES: int = 15
    # Fail closed on auth-critical paths (rate limits, token blacklist) when
    # Redis is unavailable. Set to false ONLY for local dev without Redis.
    AUTH_RATE_LIMIT_FAIL_CLOSED: bool = True
    # IP addresses/CIDRs of reverse proxies whose X-Forwarded-For/X-Real-IP
    # headers we trust. Requests from any other peer use the socket address.
    TRUSTED_PROXIES: list[str] = ["127.0.0.1", "::1"]
    # Retention cleanup interval (seconds) for login_attempts / refresh_tokens.
    RETENTION_CLEANUP_INTERVAL_SECONDS: int = 6 * 3600
    RETENTION_DELETE_BATCH_SIZE: int = 1000
    # Email outbox rows and provider events (addresses + bodies) are purged
    # after this many days by the same retention loop.
    EMAIL_RETENTION_DAYS: int = 90
    CSRF_COOKIE_NAME: str = "csrf_token"
    REFRESH_COOKIE_NAME: str = "refresh_token"
    ACCESS_COOKIE_NAME: str = "access_token"
    REFRESH_COOKIE_MAX_AGE: int = 60 * 60 * 12  # 12 hours
    ACCESS_COOKIE_MAX_AGE: int = 60 * 60 * 12  # 12 hours, matches JWT access expiry
    # Parent domain shared by the SPA and the API (e.g. ".sayvors.com").
    # Lets the SPA origin read the non-httpOnly CSRF cookie for the
    # X-CSRF-Token double-submit header in split-domain deployments.
    # None = host-only cookies (local dev). Defaults to .sayvors.com so that
    # cookies set by api.sayvors.com are also sent to web.sayvors.com and vice
    # versa. Local dev: set COOKIE_DOMAIN= in .env to get host-only cookies.
    COOKIE_DOMAIN: str | None = ".sayvors.com"

    @property
    def embeddings_enabled(self) -> bool:
        """Whether pgvector-backed semantic search runs in this process.

        Auto mode keys off ``ENVIRONMENT``: a staging or production deployment
        without pgvector would silently degrade every databank to
        keyword-only, so those default on and the migration fails loudly if
        the extension is missing. Development and test default off so a
        database without pgvector still runs the app.
        """
        if self.EMBEDDINGS_ENABLED is not None:
            return self.EMBEDDINGS_ENABLED
        return self.ENVIRONMENT not in {"development", "test"}

    @field_validator("COOKIE_DOMAIN")
    @classmethod
    def _cookie_domain(cls, v: str | None) -> str | None:
        # Empty string means host-only (for local dev on localhost)
        if v == "":
            return None
        return v
    # Cookie transport flags. Both cookies are hardcoded Secure/SameSite=None
    # by default, which is correct in production and silently breaks local dev:
    # a browser refuses a Secure cookie over plain http, so the CSRF cookie
    # never lands and EVERY non-GET call fails 403 "CSRF validation failed"
    # while GETs (which skip the check) keep working — a confusing half-broken
    # app. Set COOKIE_SECURE=false for http://localhost / ngrok-over-http dev.
    COOKIE_SECURE: bool = True
    COOKIE_SAMESITE: str = "none"  # none | lax | strict
    ALLOWED_HOSTS: list[str] = ["localhost", "127.0.0.1"]

    # ── Logging ─────────────────────────────────────────
    # "" = auto: readable console when stdout is a terminal, one-JSON-object-per-
    # line when it is piped (Docker, log shippers, aggregators). Force either
    # shape with "console" / "json". Anything else falls back to auto.
    LOG_FORMAT: str = ""

    # ── Plans / trial ───────────────────────────────────
    # Every new tenant starts on the free-trial plan with this much AI credit.
    # Granted once per tenant through the durable ledger at signup.
    TRIAL_CREDIT_CENTS: int = 1000  # $10

    # ── File uploads ────────────────────────────────────
    UPLOAD_DIR: str = "./data/uploads"
    MAX_UPLOAD_SIZE_MB: int = 100
    # Public media files (photo uploads that go to Google): stored under
    # UPLOAD_DIR/media and served at <api-origin>/media-files/... so the
    # provider can fetch them by URL. Mounted on a docker volume so
    # redeploys never wipe them.
    MEDIA_DIR: str = "./data/uploads/media"
    MEDIA_PUBLIC_PATH: str = "/media-files"
    # Force media uploads to local disk even when an S3/GCS media bucket is
    # configured. Local files are served publicly at
    # <PUBLIC_API_URL>/media-files/... (Cloudflare tunnel / reverse proxy),
    # which Google can crawl — unlike a private S3 object URL. Docs storage
    # (RAG uploads/scrapes) is unaffected.
    MEDIA_FORCE_LOCAL: bool = False
    MEDIA_MAX_MB: int = 25
    # Optional vision model ("provider:model" catalog id) used to give a
    # multimodal AI verdict on banner/promotion photos. Empty = rule-based
    # check only (no LLM cost).
    BANNER_VISION_MODEL: str = ""
    # Storage (optional; empty = local disk). GCS remains supported; S3 can
    # be selected independently for public media and private documents. S3
    # private docs require their own bucket; never reuse the media fallback.
    #   GCS_PUBLIC_BUCKET  — owner photos/videos (private bucket is fine;
    #                        media is served via 7-day signed URLs so orgs
    #                        forbidding `allUsers` policy bindings still work).
    #   GCS_PRIVATE_BUCKET — databank docs/scrapes/exports (private).
    # Auth is standard: GOOGLE_APPLICATION_CREDENTIALS points at the
    # service-account JSON (mounted as a secret, never committed).
    GCS_PUBLIC_BUCKET: str = ""
    GCS_PRIVATE_BUCKET: str = ""
    AWS_S3_BUCKET: str = ""  # shared default; per-purpose buckets override it
    S3_MEDIA_BUCKET: str = ""
    S3_DOCS_BUCKET: str = ""
    # Private, cold storage for retention archives. Never falls back to the
    # public media bucket: these exports contain customer-derived text.
    S3_ARCHIVE_BUCKET: str = ""
    AWS_REGION: str = "eu-north-1"
    AWS_S3_ENDPOINT_URL: str = ""  # optional for S3-compatible providers
    S3_MEDIA_PUBLIC_BASE_URL: str = ""  # optional CDN/custom public object base

    # ── Channel encryption ────────────────────────────────
    CHANNEL_ENCRYPTION_KEY: str = ""  # Falls back to JWT_SECRET if empty

    # ── Email (Resend) ────────────────────────────────────────
    # Server-side only. Never expose this to the frontend.
    RESEND_API_KEY: str = ""
    RESEND_URL: str = "https://api.resend.com/emails"
    # Svix signing secret from the Resend webhook (whsec_...). Empty disables
    # the webhook (503) rather than accepting unsigned delivery events.
    RESEND_WEBHOOK_SECRET: str = ""
    EMAIL_WORKER_BATCH: int = 20
    EMAIL_WORKER_CONCURRENCY: int = 4
    # Per-address OTP throttle, independent of the per-IP limits. A repeated
    # signup/resend must not turn one victim address into a mail cannon.
    OTP_RESEND_COOLDOWN_SECONDS: int = 60
    OTP_DAILY_LIMIT: int = 10
    # Same per-address protection for password-reset mail: the IP limit stops
    # one source, this stops a source rotating IPs from mailing one victim.
    FORGOT_RESEND_COOLDOWN_SECONDS: int = 60
    FORGOT_DAILY_LIMIT: int = 5
    # Never-verified signups are removed after this grace period. The archive
    # row in purged_accounts is the admin-visible trace.
    UNVERIFIED_ACCOUNT_TTL_DAYS: int = 7
    UNVERIFIED_PURGE_BATCH: int = 20
    UNVERIFIED_PURGE_INTERVAL_SECONDS: int = 3600
    # Dedicated HMAC key for one-click unsubscribe links. Kept separate from
    # JWT_SECRET so rotating the login signing key cannot invalidate every
    # opt-out link already sitting in customers' inboxes. Deployed startup
    # requires it (>= 32 chars) and rejects reusing JWT_SECRET.
    EMAIL_UNSUBSCRIBE_SECRET: str = ""
    # Newsletter campaigns expand into email_outbox in batches. The interval
    # paces delivery so a large audience does not hit Resend in one burst.
    EMAIL_CAMPAIGN_BATCH_SIZE: int = 500
    EMAIL_CAMPAIGN_INTERVAL_SECONDS: int = 60
    EMAIL_CAMPAIGN_MAX_RECIPIENTS: int = 50_000
    EMAIL_CAMPAIGN_POLL_SECONDS: int = 10
    # Trial policy used by the {tenant_free_trial_days_left} campaign variable.
    # The schema has no trial end date yet, so this is the source of truth.
    FREE_TRIAL_DAYS: int = 14
    RESEND_FROM: str = "Sayvors <noreply@sayvors.com>"
    EMAIL_FROM: str = "noreply@sayvors.com"
    # Generic /email/send is restricted to the platform sending domain unless
    # this is explicitly enabled (self-hosted relay use only).
    EMAIL_SEND_ALLOW_ANY_RECIPIENT: bool = False
    # Per-tenant cap on review-request emails per rolling 24 hours. Resend is
    # a shared sending domain: one runaway campaign can burn its reputation
    # for every tenant. 500 matches the bulk endpoint's per-call maximum, so a
    # normal campaign still fits in one day while a loop cannot drain the domain.
    BULK_EMAIL_DAILY_LIMIT: int = 500
    FRONTEND_URL: str = "http://localhost:3000"
    # Public origin of the admin console (apps/admin). Operator-facing emails
    # link here, so it must not be the tenant app's URL. Local dev default
    # matches `npm run dev` in apps/admin.
    ADMIN_CONSOLE_URL: str = "http://localhost:3001"
    # Public base URL of THIS API, used to build tracked links that customers
    # click from SMS/email/WhatsApp (e.g. https://api.sayvors.com).
    PUBLIC_API_URL: str = "http://localhost:8000"

    # MCP chart artifacts are short-lived derived images (stored privately in
    # the docs object store and served by signed URL). Bounded retention and
    # per-tenant storage cap prevent chart creation from growing unbounded.
    MCP_CHART_ARTIFACT_TTL_DAYS: int = 30
    MCP_CHART_MAX_PER_TENANT: int = 1000

    # Set by the test suite (conftest). Gates the rate-limit/LLM test bypasses
    # so prod code paths can never be disarmed by an import accident.
    TESTING: bool = False

    # Live-database sources in RAG databanks normally must resolve to globally
    # routable IPs (SSRF guard). Enable ONLY for self-hosted deployments that
    # must reach private/VPN networks.
    RAG_DB_ALLOW_PRIVATE_HOSTS: bool = False

    # LLM-polished page summaries for crawled docs (§31 Phase C). Off by
    # default: enrichment bills the tenant's LLM budget per page, so a deploy
    # must opt in deliberately. The extractive summary always remains as
    # fallback — turning this off never loses data.
    RAG_AI_SUMMARY_ENABLED: bool = False
    # Concurrent enrichment LLM calls per worker process (cost ceiling).
    RAG_AI_SUMMARY_CONCURRENCY: int = 2

    # ── Google Business Profile (Reviews) ────────────────
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REVIEWS_POLL_INTERVAL_SECONDS: int = 60  # 1 min — product wants near-real-time replies
    # Spread per-channel polls so N channels never all hit Google in the same
    # second: each channel's effective interval = base + (0..jitter).
    GOOGLE_REVIEWS_POLL_JITTER_SECONDS: int = 120
    # Q&A changes much less often than reviews. Poll independently so 1M
    # connected numbers do not make a Q&A request every review cycle.
    GOOGLE_QA_POLL_INTERVAL_SECONDS: int = 3600  # 60 min
    GOOGLE_REVIEWS_REDIRECT_URI: str = "http://localhost:8000/api/v1/channels/google/callback"
    # Dev/test mode for Google Reviews: fabricate sample reviews.
    GOOGLE_REVIEWS_MOCK: bool = False
    # GBP Pub/Sub push (NEW_REVIEW): the OIDC audience configured on the
    # push subscription. Empty disables the push endpoint entirely —
    # fail-closed, the 60s poll remains the only ingress.
    GOOGLE_PUBSUB_PUSH_AUDIENCE: str = ""
    # Second OIDC check: the push subscription's own service-account email.
    # When set, a correctly-signed token minted by any other identity is
    # rejected even though it passed signature/audience/expiry.
    GOOGLE_PUBSUB_PUSH_EMAIL: str = ""
    # Local Posts accept media ONLY as a public sourceUrl; Google refuses raw
    # bytes for posts. This flag uploads the bytes into Google's own
    # location-media store (startUpload -> dataRef) and uses the returned
    # googleUrl as the post's sourceUrl. Kept behind a flag because Google
    # processes staged media asynchronously: localPosts.create with the
    # not-yet-ready googleUrl returned a deterministic 500 INTERNAL in live
    # testing, and the staged item also appears in the gallery. Default OFF —
    # hand Google a public https JPEG/PNG URL instead. When a bucket is
    # configured, set it explicitly there.
    GOOGLE_POST_MEDIA_STAGING: bool = False

    # IANA zone used to render Google EVENT/OFFER wall-clock times when the
    # request does not carry one (legacy post rows). The composer sends the
    # merchant's own zone per publish. UTC here is neutral, never a hardcoded
    # country offset.
    GOOGLE_POST_TIMEZONE: str = "UTC"

    # ── Google Business Profile: edit-status polling ─────────────────────
    # The Locations page shows Google's real per-field edit lifecycle and
    # refreshes it while the page is open. Every refresh costs Business
    # Information API calls, and the default project quota is 300 requests
    # per minute. This budget caps edit-status refreshes so polling can never
    # starve publishing, the reviews poller or media. Raise it only after
    # Google approves a quota increase.
    GBP_STATUS_QPM_BUDGET: int = 120
    # A snapshot younger than this is served from cache, so N open tabs on
    # the same branch share one Google fan-out. This is the number that makes
    # per-minute polling safe; 0 disables caching (tests only).
    GBP_STATUS_CACHE_SECONDS: int = 55
    # Idle cadence: once every section is accepted there is nothing to watch,
    # so the snapshot lives five minutes and the UI polls five-minute cadence.
    GBP_STATUS_IDLE_SECONDS: int = 300
    # Attributes live on their own endpoint and change only when the merchant
    # edits them — and every successful push invalidates the snapshot anyway.
    # This is how long a clean attribute reading is reused, so a steady
    # profile stops spending a call a minute to be told nothing changed. A
    # pending attribute falls back to the 60s cadence on its own.
    GBP_STATUS_ATTRIBUTES_SECONDS: int = 300

    # ── Google Places API (New) ──────────────────────────────────────────
    # Server-side key for two features: resolving free-text service areas to
    # Google Place IDs, and the nearby-competitor peer set. Empty means both
    # degrade honestly (local save / "not connected") rather than inventing
    # place IDs or peers. Never log or return this value.
    GOOGLE_PLACES_API_KEY: str = ""
    # Rank-grid requests per tenant per month. Each grid point is one billed
    # Places search (no dedup), so this is the cost cap: 500 requests ≈ $16/mo
    # at Text Search Pro pricing after the project's free tier. 0 = unlimited
    # (development only).
    LOCAL_RANK_MONTHLY_REQUESTS: int = 500
    # Radius for the nearby search and how long a snapshot stays fresh.
    BENCHMARK_PEER_RADIUS_METERS: int = 5000
    BENCHMARK_PEER_MAX_RESULTS: int = 20
    BENCHMARK_SNAPSHOT_TTL_HOURS: int = 24
    # Scheduled competitor monitoring: eligible Pro tenants with an active
    # Google location are refreshed at most once per window, and each sweep
    # is bounded so Places spend stays predictable across worker replicas.
    COMPETITOR_REFRESH_WORKER_TICK_SECONDS: int = 300
    COMPETITOR_SCHEDULED_REFRESH_HOURS: int = 24
    COMPETITOR_SCHEDULED_BATCH_SIZE: int = 50
    COMPETITOR_SCHEDULED_CONCURRENCY: int = 4

    # ── Outscraper (public Google Maps data for benchmarking) ───────────
    # Used for competitor benchmark snapshots/reviews when configured. The
    # tenant's own connected location still comes from GBP OAuth. Never log
    # or return this value.
    OUTSCRAPER_API_KEY: str = ""

    # ── Free Google benchmark endpoints ────────────────────────────────────
    # Deprecated compatibility fields: existing staging .env files may still
    # contain these. They are accepted so Settings' extra-forbid guard does not
    # crash boot, but nothing reads them — the gosom sidecar is retired.
    GOSOM_SCRAPER_URL: str = ""
    GOSOM_PROXIES: str = ""
    # Search + place facts + BOQ review history need no key or sidecar.
    # Disable review paging to refresh metadata only, without changing the
    # selected provider.
    BOQ_REVIEWS_ENABLED: bool = True
    # Optional proxy pool for the free Google endpoints (benchmark search,
    # place detail, reviews), comma-separated: http://user:pass@host:port.
    # Empty = direct from the server IP. Routes are sticky per place and a
    # blocked proxy is rested automatically — see modules/benchmark/net.py.
    # Set this the moment Google starts answering the server with empty
    # responses or 429s. Never log or return this value.
    GOOGLE_SCRAPER_PROXIES: str = ""
    # ── Analytics / business intelligence ────────────────────────────────
    # How often the Google Business Profile performance sync runs (impressions,
    # website clicks, calls, direction requests -> location_daily_metrics).
    ANALYTICS_PERFORMANCE_SYNC_INTERVAL_SECONDS: int = 6 * 3600
    # How many days of daily metrics to pull per sync pass.
    ANALYTICS_PERFORMANCE_DAYS_BACK: int = 30
    # How often the messaging rollup worker recomputes channel_daily_metrics
    # (message volume + response health per WhatsApp/IG/FB channel). Fresh
    # enough that the unanswered snapshot reads as "now", cheap enough to
    # never matter.
    MESSAGING_ROLLUP_INTERVAL_SECONDS: int = 900
    CONVERSATION_INSIGHTS_INTERVAL_SECONDS: int = 86400  # daily
    MARKET_BENCHMARKS_INTERVAL_SECONDS: int = 86400  # daily
    FOLLOWER_SNAPSHOT_INTERVAL_SECONDS: int = 86400  # daily

    # ── Sayvors Guard (GBP monitoring) ──────────────────────────────────
    # Each monitored Google location is snapshotted twice daily. The worker
    # sweeps a bounded batch every 5 minutes so 1M-location deployments can
    # add replicas horizontally; next_check_at is persisted per channel.
    GUARD_SNAPSHOT_INTERVAL_HOURS: int = 12
    GUARD_WORKER_TICK_SECONDS: int = 300
    GUARD_BATCH_SIZE: int = 50
    GUARD_CONCURRENCY: int = 8
    GUARD_CHANGE_RETENTION_DAYS: int = 365
    # Brand protection / fake-listing scan. Bounded keyword queries and one
    # Places Text Search page per keyword keep cost predictable at scale.
    GUARD_BRAND_SCANNING_ENABLED: bool = True
    GUARD_BRAND_SCAN_INTERVAL_HOURS: int = 12
    GUARD_BRAND_SCAN_TICK_SECONDS: int = 300
    GUARD_BRAND_SCAN_BATCH_SIZE: int = 50
    GUARD_BRAND_SCAN_CONCURRENCY: int = 4
    GUARD_BRAND_MAX_KEYWORDS: int = 8
    GUARD_BRAND_MAX_QUERIES_PER_SCAN: int = 40
    GUARD_BRAND_MAX_RESULTS: int = 20
    GUARD_BRAND_MAX_PLACES_PER_SCAN: int = 100
    GUARD_BRAND_DEFAULT_RADIUS_METERS: int = 15000
    # When GOOGLE_PLACES_API_KEY is missing or a Places call fails, fall back
    # to the free Google Maps search endpoint so scans still run (less detail).
    GUARD_BRAND_FREE_MAPS_FALLBACK: bool = True
    # Website protection runs inside the same scheduled/manual brand scan.
    # Discovery is bounded per scan; page fetches are SSRF-safe and capped.
    GUARD_BRAND_WEBSITE_ENABLED: bool = True
    GUARD_BRAND_WEBSITE_MAX_SEARCH_QUERIES: int = 3
    GUARD_BRAND_WEBSITE_MAX_CANDIDATES: int = 30
    GUARD_BRAND_WEBSITE_MAX_FETCHES: int = 8
    GUARD_BRAND_WEBSITE_FETCH_CONCURRENCY: int = 4
    GUARD_BRAND_WEBSITE_FETCH_TIMEOUT_SECONDS: float = 6.0
    GUARD_BRAND_WEBSITE_MAX_PAGE_BYTES: int = 524288
    GUARD_BRAND_WEBSITE_CT_ENABLED: bool = True
    GUARD_BRAND_WEBSITE_CT_TIMEOUT_SECONDS: float = 8.0
    GUARD_BRAND_WEBSITE_CT_MAX_BYTES: int = 2097152
    GUARD_BRAND_WEBSITE_CT_ATTEMPTS: int = 2
    # Phase 1: permutations + DNS prefilter, RDAP/DNS/TLS evidence, CT fallback.
    GUARD_BRAND_WEBSITE_MAX_PERMUTATIONS: int = 200
    GUARD_BRAND_WEBSITE_PERMUTATION_DNS_CONCURRENCY: int = 20
    GUARD_BRAND_WEBSITE_SHADOW: bool = False
    GUARD_BRAND_WEBSITE_CTLOGS_ENABLED: bool = True
    GUARD_BRAND_WEBSITE_CERTSPOTTER_ENABLED: bool = True
    SSL_MATE_CT_API_KEY: str = ""
    CTLOGS_API_KEY: str = ""
    GOOGLE_WEB_RISK_API_KEY: str = ""
    # Guard media protection: runs in the same brand scan on the brand's
    # scan_interval_hours cadence. First sync baselines existing gallery and
    # review media without checking; later syncs download/check only new
    # items (bounded per scan). Vision classification uses an admin-configured
    # model (platform banner_vision_model / GUARD_BRAND_MEDIA_VISION_MODEL);
    # with no model configured only deterministic metadata rules run.
    GUARD_BRAND_MEDIA_ENABLED: bool = True
    GUARD_BRAND_MEDIA_SHADOW: bool = False
    GUARD_BRAND_MEDIA_VISION_MODEL: str = ""
    GUARD_BRAND_MEDIA_MAX_LOCATIONS: int = 20
    GUARD_BRAND_MEDIA_MAX_CHECKS_PER_SCAN: int = 20
    GUARD_BRAND_MEDIA_MAX_ITEMS_PER_LOCATION: int = 200
    GUARD_BRAND_MEDIA_MAX_ATTEMPTS: int = 3
    GUARD_BRAND_MEDIA_MAX_BYTES: int = 8 * 1024 * 1024
    GUARD_BRAND_MEDIA_TIMEOUT_SECONDS: float = 15.0
    GUARD_BRAND_MEDIA_RETENTION_DAYS: int = 90
    GUARD_ALERT_RETENTION_DAYS: int = 365
    # Persisted chart rollups (monthly rating movement) are reused for this
    # long before a fresh source aggregation runs.
    ANALYTICS_ROLLUP_TTL_SECONDS: int = 300

    # ── LLM ────────────────────────────────────────────
    # Provider keys live exclusively in the database (Admin → LLMs).
    # No LLM keys are read from the environment.
    # Hard ceiling for one provider call through the gateway (complete or
    # stream). Without it a stalled provider holds a worker slot forever.
    # 60s sits above OpenAI's 45s HTTP timeout so normal generations are
    # unaffected; a stuck call raises ProviderError(504) and refunds the hold.
    LLM_REQUEST_TIMEOUT_SECONDS: float = 60.0
    # Overall ceiling for the LLM stage(s) of one inbound AI reply (first
    # completion + optional facts-tool follow-up). The reply path passes its
    # remaining budget into each gateway call so two slow calls cannot stack.
    AI_REPLY_DEADLINE_SECONDS: float = 90.0

    # ── Speech-to-text (Faster-Whisper / CTranslate2) ──────────────────
    # General-purpose speech transcription: any audio URL from any channel
    # (WhatsApp voice notes, Instagram voice messages, Facebook voice notes,
    # Telegram voice messages, Google voice posts, user uploads, etc.).
    # Not hardcoded to any platform — any caller can enqueue an STT job.
    STT_MODEL: str = "base"              # tiny, base, small, medium, large-v1, large-v2, large-v3
    STT_DEVICE: str = "cpu"              # cpu | cuda | auto
    STT_COMPUTE_TYPE: str = "int8"       # int8 | int8_float16 | float16 | float32 (device dependent)
    STT_BEAM_SIZE: int = 5
    STT_VAD_FILTER: bool = True          # voice activity detection: skips silent segments
    STT_MAX_FILE_MB: int = 100           # max audio file size for transcription

    # Scheduled-post publisher: how often due posts are pushed to Google.
    POSTS_PUBLISH_INTERVAL_SECONDS: int = 300  # 5 min
    # Scheduled-media publisher: how often due photos go live on Google.
    MEDIA_PUBLISH_INTERVAL_SECONDS: int = 300  # 5 min
    # How often the cover-monitor checks whether Google kept the banner we set.
    # Six hours is enough to notice a swap the same day without polling Google.
    COVER_MONITOR_INTERVAL_HOURS: int = 6

    # ── Platform admin (separate password, no user record) ──────
    # Bcrypt hash of the admin password. Empty = admin API disabled.
    # Generate: python -c "import bcrypt; print(bcrypt.hashpw(b'PW', bcrypt.gensalt()).decode())"
    # -- Meta integrations (WhatsApp / Facebook / Instagram) --
    # Platform-level app credentials (same precedent as Google OAuth:
    # app-owned env, per-tenant tokens encrypted in the database).
    # Never expose these to the frontend.
    META_APP_ID: str = ""
    META_APP_SECRET: str = ""
    # Dedicated user-login app (Continue with Facebook). Empty = fall back to
    # the platform META_APP_ID/SECRET (same values for now; split later by env only).
    META_LOGIN_APP_ID: str = ""
    META_LOGIN_APP_SECRET: str = ""

    # Lead escalation knobs (threshold, resume window, reminder window,
    # recipients) are deliberately NOT here -- they are per-tenant, edited by
    # the owner in lead_settings and clamped by
    # lead_engine.normalize_lead_settings.

    @property
    def facebook_login_app_id(self) -> str:
        return self.META_LOGIN_APP_ID or self.META_APP_ID

    @property
    def facebook_login_app_secret(self) -> str:
        return self.META_LOGIN_APP_SECRET or self.META_APP_SECRET
    META_GRAPH_API_VERSION: str = "v26.0"
    # New Meta OAuth connections. Existing connections keep working when these
    # are false; only the Connect flow is gated (UI + API + callback).
    META_FACEBOOK_CONNECT_ENABLED: bool = False
    META_INSTAGRAM_CONNECT_ENABLED: bool = False
    # WhatsApp has no OAuth gate of its own today; the flag exists for
    # symmetry so every channel's Connect entry point can be paused from env.
    # Default true preserves the existing always-on behavior.
    META_WHATSAPP_CONNECT_ENABLED: bool = True
    # New X (Twitter) connections. Same contract as the Meta flags: gates the
    # Connect entry point only, never existing channels or their messages.
    # Off in staging/production, on in local development while the integration
    # is being built.
    X_CONNECT_ENABLED: bool = False
    # OAuth 2.0 PKCE (X's only supported flow; OAuth 1.0a retires 2027-01-31).
    X_CLIENT_ID: str = ""
    X_CLIENT_SECRET: str = ""
    X_REDIRECT_URI: str = "http://localhost:8000/api/v1/channels/x/callback"
    # App-wide webhook and the daily spend guard; both are used from Phase 1.
    X_WEBHOOK_ID: str = ""
    X_WEBHOOK_URL: str = ""
    X_DAILY_BUDGET_USD: float = 5.0

    # ── Foodics POS ────────────────────────────────────────
    # Gates the Connect entry point only; existing connections keep working.
    FOODICS_CONNECT_ENABLED: bool = False
    FOODICS_CLIENT_ID: str = ""
    FOODICS_CLIENT_SECRET: str = ""
    FOODICS_REDIRECT_URI: str = "http://localhost:8000/api/v1/integrations/foodics/callback"
    # v5 API base. A base containing "sandbox" also points the consent screen
    # at console-sandbox.foodics.com (see integrations/foodics/oauth.py).
    FOODICS_API_BASE: str = "https://api-sandbox.foodics.com/v5"
    FOODICS_WEBHOOK_URL: str = ""
    # Foodics does not sign its webhooks, so the URL itself carries a secret:
    # the webhook is registered as <FOODICS_WEBHOOK_URL>?token=<this>. Empty
    # means every webhook is rejected (fail closed).
    FOODICS_WEBHOOK_SECRET: str = ""
    META_OAUTH_REDIRECT_URI: str = "http://localhost:8000/api/v1/meta/facebook/callback"
    META_WEBHOOK_VERIFY_TOKEN: str = ""
    # Embedded Signup v4 Builder configuration id (App Dashboard ->
    # WhatsApp -> Embedded Signup Builder). Frontend passes it to FB.login.
    META_WHATSAPP_CONFIG_ID: str = ""
    # Separate Builder configuration for WhatsApp Coexistence ("Connect
    # existing" — the customer keeps their number and their own WhatsApp
    # Business App). Meta scopes the two flows to different configurations,
    # so they cannot share one config_id. Empty = fall back to
    # META_WHATSAPP_CONFIG_ID, which is only correct if Meta has since
    # merged the flows — otherwise coexistence silently opens the standard
    # (new-number) onboarding and the merchant never sees their app.
    META_WHATSAPP_COEXISTENCE_CONFIG_ID: str = ""
    # Tech Provider solution id (Tech Provider Portal -> Solutions). When
    # set, the frontend uses the v4 app_only_install FB.login extras.
    META_SOLUTION_ID: str = ""
    # Facebook Login for Business configuration id (dashboard configuration
    # with token type + assets + permissions). Used to build the dialog URL.
    META_FACEBOOK_CONFIG_ID: str = ""
    META_INSTAGRAM_CONFIG_ID: str = ""
    # Sayvors tenant messaging quota per calendar month, keyed by users.plan.
    # This is OUR quota surfaced in the UI — never Meta's messaging tier, which
    # stays invisible to tenants on purpose.
    PLAN_MESSAGE_LIMITS: dict[str, int] = {"free": 1000, "pro": 25000}

    ADMIN_PASSWORD_HASH: str = ""
    ADMIN_BOOTSTRAP_USERNAME: str = ""
    ADMIN_BOOTSTRAP_PASSWORD: str = ""
    ADMIN_SESSION_MINUTES: int = 120
    # Global (IP-independent) consecutive-failure lockout for the admin login,
    # so per-IP rate limits are not the only brute-force control.
    ADMIN_MAX_CONSECUTIVE_FAILURES: int = 10
    # httpOnly cookie the admin login sets; sessionStorage must never hold
    # the admin token (XSS-readable storage).
    ADMIN_COOKIE_NAME: str = "sayvors_admin_token"

    model_config = {"env_file": ".env"}


settings = Settings()

if settings.JWT_SECRET == "change-me-in-production":
    import sys
    print("FATAL: JWT_SECRET must be set to a strong random value in .env", file=sys.stderr)
    print("  Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(64))\"", file=sys.stderr)
    sys.exit(1)


def validate_production_settings() -> None:
    """Fail-closed startup gate for deployed environments.

    Everything except development/test is treated as deployed, so staging
    enforces the same checks while keeping ENVIRONMENT=staging. Dev-tolerant
    defaults become boot-time fatal errors, so a half-configured deploy can
    never serve traffic insecurely by accident.
    """
    import sys

    errors: list[str] = []
    if len(settings.JWT_SECRET) < 32:
        errors.append("JWT_SECRET must be >= 32 chars (looks like a placeholder)")
    if not settings.CHANNEL_ENCRYPTION_KEY:
        errors.append(
            "CHANNEL_ENCRYPTION_KEY must be set explicitly "
            "(the JWT_SECRET fallback is not acceptable for stored channel tokens)"
        )
    if not settings.ADMIN_PASSWORD_HASH:
        errors.append("ADMIN_PASSWORD_HASH must be set (admin panel must be intentional)")
    if not settings.ALLOWED_HOSTS or "*" in settings.ALLOWED_HOSTS:
        errors.append("ALLOWED_HOSTS must list explicit production hosts (no wildcard)")
    if not settings.CORS_ORIGINS or any("localhost" in o for o in settings.CORS_ORIGINS):
        errors.append("CORS_ORIGINS must list the real frontend origin(s), not localhost")
    if settings.CORS_ORIGIN_REGEX and "localhost" in settings.CORS_ORIGIN_REGEX:
        errors.append("CORS_ORIGIN_REGEX must not reference localhost in a deployed environment")
    if "localhost" in settings.FRONTEND_URL:
        errors.append("FRONTEND_URL must not reference localhost in a deployed environment")
    if "localhost" in settings.PUBLIC_API_URL:
        errors.append("PUBLIC_API_URL must point at the public API origin in a deployed environment")
    if "localhost" in settings.GOOGLE_REVIEWS_REDIRECT_URI:
        errors.append("GOOGLE_REVIEWS_REDIRECT_URI must not reference localhost in a deployed environment")
    if "localhost" in settings.META_OAUTH_REDIRECT_URI:
        errors.append("META_OAUTH_REDIRECT_URI must not reference localhost in a deployed environment")
    if settings.EMAIL_SEND_ALLOW_ANY_RECIPIENT:
        errors.append("EMAIL_SEND_ALLOW_ANY_RECIPIENT must stay off (open-relay guard)")
    if settings.RAG_DB_ALLOW_PRIVATE_HOSTS:
        errors.append("RAG_DB_ALLOW_PRIVATE_HOSTS must stay off (SSRF guard)")
    # TESTING is a normal setting read from the env file, not just a test
    # fixture. When it leaks into a deploy it skips the Meta webhook HMAC and
    # disarms ~25 rate limits; a typo must fail at boot, not silently open the
    # ingress. GOOGLE_REVIEWS_MOCK fabricates reviews, which must never reach
    # a real tenant.
    if settings.TESTING:
        errors.append(
            "TESTING must stay off in a deployed environment "
            "(it disables webhook signature checks and rate limits)"
        )
    if settings.GOOGLE_REVIEWS_MOCK:
        errors.append(
            "GOOGLE_REVIEWS_MOCK must stay off in a deployed environment "
            "(it fabricates reviews)"
        )
    if not settings.EMAIL_UNSUBSCRIBE_SECRET:
        errors.append(
            "EMAIL_UNSUBSCRIBE_SECRET must be set "
            "(JWT_SECRET rotation must not invalidate unsubscribe links)"
        )
    elif len(settings.EMAIL_UNSUBSCRIBE_SECRET) < 32:
        errors.append("EMAIL_UNSUBSCRIBE_SECRET must be >= 32 chars")
    elif settings.EMAIL_UNSUBSCRIBE_SECRET == settings.JWT_SECRET:
        errors.append(
            "EMAIL_UNSUBSCRIBE_SECRET must differ from JWT_SECRET "
            "(otherwise rotating JWT still breaks opt-out links)"
        )
    if errors:
        print("FATAL: deployed configuration validation failed:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)


if settings.ENVIRONMENT not in {"development", "test"}:
    validate_production_settings()
