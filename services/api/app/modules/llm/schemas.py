from pydantic import BaseModel, Field


class ConversationCreate(BaseModel):
    title: str | None = None
    # Resolved from the tenant's enabled models when omitted — no hardcoded id.
    model: str | None = None
    system_prompt: str | None = None


class ConversationResponse(BaseModel):
    id: str
    title: str | None = None
    model: str
    created_at: str
    updated_at: str


class ConversationListResponse(BaseModel):
    conversations: list[ConversationResponse]
    total: int


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=10000)


class MessageResponse(BaseModel):
    id: str
    role: str
    content: str
    tokens: int | None = None
    created_at: str


class MessageListResponse(BaseModel):
    messages: list[MessageResponse]
    total: int


class ChatRequest(BaseModel):
    # Resolved from the tenant's enabled models when omitted.
    model: str | None = None
    conversation_id: str | None = None
    system_prompt: str | None = None
    messages: list[MessageCreate]
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1000, ge=1, le=100_000)
    stream: bool = False


class ChatResponse(BaseModel):
    conversation_id: str
    message: MessageResponse
    usage: dict


class ModelResponse(BaseModel):
    id: str
    name: str
    provider: str
    context: int
    max_output: int
    supports_stream: bool
    available: bool = False
    key_source: str = "none"  # database | env | none | disabled


class ModelListResponse(BaseModel):
    models: list[ModelResponse]


class UsageModelRow(BaseModel):
    model: str
    api_model: str = ""
    calls: int = 0
    total_tokens: int = 0
    avg_latency_ms: int = 0


class UsagePurposeRow(BaseModel):
    purpose: str
    calls: int = 0
    total_tokens: int = 0


class UsageDayRow(BaseModel):
    day: str
    total_tokens: int = 0
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    avg_latency_ms: int = 0


class UsageTotals(BaseModel):
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    avg_latency_ms: int = 0


class UsageOwnerResponse(BaseModel):
    replies_drafted: int = 0
    reviews_analysed: int = 0
    credit_used_cents: int = 0


class UsageEngineeringResponse(BaseModel):
    by_model: list[UsageModelRow] = []
    by_purpose: list[UsagePurposeRow] = []


class UsageSummaryResponse(BaseModel):
    days: int = 30
    totals: UsageTotals
    owner: UsageOwnerResponse = UsageOwnerResponse()
    engineering: UsageEngineeringResponse | None = None
    daily: list[UsageDayRow] = []
