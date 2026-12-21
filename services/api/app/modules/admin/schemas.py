from pydantic import BaseModel, Field


class AdminOverview(BaseModel):
    users_total: int
    users_verified: int
    signups_last_7d: int
    connections: int
    last_synced_at: str | None = None
    reviews_total: int
    posts_total: int
    posts_by_status: dict[str, int] = {}
    replies_by_status: dict[str, int] = {}
    media_by_status: dict[str, int] = {}
    databanks_total: int
    documents_total: int
    outbox_pending: int
    outbox_failed: int
    ingest_failed: int


class AdminTenant(BaseModel):
    id: str
    email: str
    first_name: str | None = None
    last_name: str | None = None
    email_verified: bool = False
    created_at: str | None = None
    last_active_at: str | None = None
    has_connection: bool = False
    listing_name: str | None = None
    last_synced_at: str | None = None
    reviews: int = 0
    posts: int = 0
    databanks: int = 0
    plan: str = "free"
    ai_credit_cents: int = 0
    # Seats occupied by team members (users whose workspace is this owner).
    team_members: int = 0
    suspended_at: str | None = None
    suspension_reason: str | None = None


class AdminTenantList(BaseModel):
    total: int
    items: list[AdminTenant]


class AdminTenantDetail(AdminTenant):
    recent_reviews: list[dict] = []
    recent_posts: list[dict] = []
    ai_balance_cents: int | None = None
    ai_spent_30d_cents: int = 0
    ai_spent_30d_micro_usd: int = 0


class UsageTenantRow(BaseModel):
    tenant_id: str | None = None
    email: str = "—"
    calls: int = 0
    total_tokens: int = 0
    avg_latency_ms: int = 0
    last_seen: str | None = None


class UsageModelRow(BaseModel):
    model: str
    api_model: str = ""
    calls: int = 0
    total_tokens: int = 0


class UsageTotals(BaseModel):
    calls: int = 0
    total_tokens: int = 0
    active_tenants: int = 0


class UsageDayRow(BaseModel):
    day: str
    total_tokens: int = 0
    calls: int = 0


class AdminUsageOverview(BaseModel):
    days: int = 30
    totals: UsageTotals
    per_tenant: list[UsageTenantRow] = []
    per_model: list[UsageModelRow] = []
    daily: list[UsageDayRow] = []


class VoiceEngineUsageRow(BaseModel):
    engine: str  # voice:<provider>:<tier>, e.g. voice:edge:simple
    provider: str = ""
    api_model: str = ""  # voice/model name, e.g. en-US-JennyNeural
    notes: int = 0
    calls: int = 0
    chars: int = 0
    failures: int = 0
    avg_latency_ms: int = 0


class VoiceUsageTotals(BaseModel):
    notes: int = 0
    calls: int = 0
    failed: int = 0
    chars: int = 0
    avg_latency_ms: int = 0
    active_engines: int = 0


class VoiceUsageDayRow(BaseModel):
    day: str
    notes: int = 0
    chars: int = 0


class VoiceAsrEngineRow(BaseModel):
    engine: str
    provider: str = ""
    api_model: str = ""
    calls: int = 0
    duration_ms: int = 0
    failures: int = 0
    avg_latency_ms: int = 0


class VoiceAsrTotals(BaseModel):
    calls: int = 0
    transcriptions: int = 0
    duration_ms: int = 0
    failed: int = 0
    avg_latency_ms: int = 0


class VoiceAsrUsage(BaseModel):
    totals: VoiceAsrTotals
    per_engine: list[VoiceAsrEngineRow] = []


class AdminVoiceUsageOverview(BaseModel):
    days: int = 30
    totals: VoiceUsageTotals
    per_engine: list[VoiceEngineUsageRow] = []
    daily: list[VoiceUsageDayRow] = []
    asr: VoiceAsrUsage | None = None


class LlmProviderStatus(BaseModel):
    provider: str
    key_source: str  # database | none | disabled
    enabled: bool = True
    has_key: bool = False
    models: list["LlmModelStatus"] = []


class LlmModelStatus(BaseModel):
    id: str
    name: str
    enabled: bool = True
    tested_ok: bool | None = None
    tested_at: str | None = None
    custom: bool = False
    supports_vision: bool | None = None


class LlmModelUpdate(BaseModel):
    enabled: bool
    supports_vision: bool | None = None


class LlmModelCreate(BaseModel):
    id: str = Field(..., min_length=3, max_length=100)
    name: str = Field(..., min_length=1, max_length=120)
    provider: str = Field(..., min_length=1, max_length=32)
    api_model: str = Field(..., min_length=1, max_length=200)
    api_url: str | None = Field(None, max_length=500)
    context_window: int = Field(32000, ge=1024, le=2000000)
    max_output: int = Field(4096, ge=128, le=200000)
    supports_stream: bool = True
    supports_vision: bool = False
    enabled: bool = True


class LlmModelTestResult(BaseModel):
    model_id: str
    ok: bool
    latency_ms: int = 0
    detail: str = ""
    reply: str = ""


class RemoteModel(BaseModel):
    id: str
    name: str
    expiration_date: str | int | None = None


class SavedModel(BaseModel):
    id: str
    name: str
    provider: str
    api_model: str
    enabled: bool = True
    custom: bool = False
    tested_ok: bool | None = None
    tested_at: str | None = None
    supports_vision: bool | None = None
    expiration_date: str | int | None = None


class LlmProviderUpdate(BaseModel):
    api_key: str | None = Field(None, max_length=500)
    enabled: bool | None = None


class LlmTestResult(BaseModel):
    provider: str
    ok: bool
    latency_ms: int = 0
    detail: str = ""


class HealthService(BaseModel):
    name: str
    kind: str
    ok: bool
    latency_ms: int = 0
    detail: str = ""
    enabled: bool = True
    key_source: str = ""


class HealthFailure(BaseModel):
    source: str
    type: str
    message: str = ""
    at: str | None = None


class AdminHealth(BaseModel):
    status: str
    checked_at: str | None = None
    uptime_seconds: int = 0
    probe: bool = False
    services: list[HealthService] = []
    recent_failures: list[HealthFailure] = []


class PlatformStats(BaseModel):
    platform: str
    label: str
    connected: int = 0
    connected_total: int = 0
    messages: int = 0
    messages_in: int = 0
    messages_out: int = 0


class OverviewTotals(BaseModel):
    users: int = 0
    tenants: int = 0
    businesses: int = 0
    reviews: int = 0
    messages: int = 0
    posts: int = 0


class OverviewWindowDelta(BaseModel):
    users: int = 0
    tenants: int = 0
    businesses: int = 0
    reviews: int = 0
    messages: int = 0
    messages_in: int = 0
    messages_out: int = 0
    ai_replies: int = 0
    posts: int = 0


class OverviewLast24h(BaseModel):
    users: int = 0
    reviews: int = 0
    messages: int = 0
    messages_in: int = 0
    messages_out: int = 0
    ai_replies: int = 0


class AdminOverviewStats(BaseModel):
    window: str = "30d"
    window_start: str | None = None
    generated_at: str | None = None
    totals: OverviewTotals
    window_delta: OverviewWindowDelta
    last_24h: OverviewLast24h
    platforms: list[PlatformStats] = []


class EmailRequeueRequest(BaseModel):
    """Retry permanently failed emails. ``ids=None`` retries the oldest batch."""

    ids: list[str] | None = None
    limit: int = Field(default=100, ge=1, le=200)


class MetaReplayRequest(BaseModel):
    """Replay dead/ambiguous Meta message.received events (bounded)."""

    ids: list[str] | None = None
    limit: int = Field(default=20, ge=1, le=100)


class LiveStats(BaseModel):
    minutes: int
    generated_at: str | None = None
    messages: int = 0
    messages_in: int = 0
    messages_out: int = 0
    ai_replies: int = 0
    new_users: int = 0
    new_reviews: int = 0
    businesses_connected: int = 0
    businesses_disconnected: int = 0
    active_platforms: int = 0
    top_platform: str | None = None
