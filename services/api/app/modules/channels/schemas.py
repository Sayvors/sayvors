from pydantic import BaseModel, Field


class ChannelCreate(BaseModel):
    platform: str = Field(..., description="facebook, instagram, x, telegram, whatsapp, linkedin, google_reviews")
    access_token: str | None = None
    refresh_token: str | None = None
    platform_user_id: str | None = Field(None, description="Platform account id (Google: Business account id)")
    display_name: str | None = None
    location_id: str | None = Field(None, description="Google Business Profile location id (google_reviews only)")
    webhook_secret: str | None = None


class ChannelResponse(BaseModel):
    id: str
    platform: str
    platform_user_id: str | None = None
    display_name: str | None = None
    status: str
    avatar_url: str | None = None
    created_at: str
    # Where this channel came from: "google" = native Google OAuth. Lets the
    # UI show each branch once.
    source: str | None = None
    # Google location id for native channels.
    listing_id: str | None = None
    # Google Place ID / Maps URL, when the provider supplied them. Native
    # Google channels need the Place ID for the review-request QR/link.
    place_id: str | None = None
    maps_url: str | None = None
    # Stable public Sayvors review page URL for this location (Google
    # channels only), safe to share without login.
    review_link: str | None = None
    # Google listing profile fields. `profile_fields_checked` distinguishes
    # "Google says there is no phone/website" from "not fetched yet".
    phone: str | None = None
    website: str | None = None
    profile_fields_checked: bool = False
    # Stored Sayvors-side Google verification state, batch-loaded by list routes.
    verification_status: str | None = None
    verified: bool = False


class ChannelListResponse(BaseModel):
    channels: list[ChannelResponse]
    total: int


class VerificationRequest(BaseModel):
    # Only the methods Google exposes to normal merchants. Video verification
    # is a Business Profile UI flow with no API method, and TRUSTED_PARTNER is
    # reserved for Google-vetted partners, so neither can be started here.
    method: str = Field(..., pattern="^(PHONE_CALL|SMS|EMAIL|ADDRESS|AUTO)$")
    language_code: str = Field("en", min_length=2, max_length=20)
    # PHONE_CALL/SMS: one of the phone numbers Google returned.
    phone_number: str | None = Field(None, max_length=40)
    # EMAIL: one of the addresses Google returned (local part may be editable).
    email_address: str | None = Field(None, max_length=255)
    # ADDRESS: contact name for the postcard.
    mailer_contact: str | None = Field(None, max_length=255)


class VerificationCompleteRequest(BaseModel):
    pin: str = Field(..., min_length=1, max_length=20)


class VerificationResponse(BaseModel):
    channel_id: str
    status: str
    method: str | None
    contact_target: str | None
    attempts: int
    requested_at: str | None
    verified_at: str | None
    provider_managed: bool = True
    # Live Google state, refreshed on every read.
    has_voice_of_merchant: bool | None = None
    has_business_authority: bool | None = None
    # What Google currently has for this location. Verification is blocked by
    # bad data more often than by a missing API method; show the data instead
    # of a generic error.
    location_address: str | None = None
    location_country: str | None = None
    location_phone: str | None = None
    location_website: str | None = None
    account_name: str | None = None
    options: list[dict] = Field(default_factory=list)
    verifications: list[dict] = Field(default_factory=list)
    provider_name: str | None = None
    provider_error: str | None = None
    # Stable code for the UI to localize; provider_error remains the English
    # fallback for older clients.
    provider_error_code: str | None = None


class ConnectImportItemOut(BaseModel):
    id: str
    channel_id: str
    review_id: str
    location_name: str | None = None
    reviewer_name: str | None = None
    rating: int
    review_text: str | None = None
    review_time: str | None = None
    status: str
    reply_id: str | None = None
    draft_text: str | None = None
    selected: bool = False
    error: str | None = None


class ConnectImportLocationOut(BaseModel):
    channel_id: str
    name: str
    address: str | None = None
    status: str
    items: list[ConnectImportItemOut] = Field(default_factory=list)


class ConnectImportProgressOut(BaseModel):
    total_locations: int
    fetched_locations: int
    total_reviews: int
    fetched_reviews: int
    total_drafts: int
    drafts_ready: int
    drafts_failed: int


class ConnectImportSessionOut(BaseModel):
    id: str
    status: str
    scope_days: int
    draft_choice: str | None = None
    progress: ConnectImportProgressOut
    locations: list[ConnectImportLocationOut] = Field(default_factory=list)
    events: list[dict] = Field(default_factory=list)
    summary: dict | None = None
    error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ConnectImportLatestOut(BaseModel):
    session: ConnectImportSessionOut | None = None


class ConnectImportStart(BaseModel):
    scope_days: int = Field(..., description="30, 180, 365 or 0 for all time")
    draft_choice: str = Field(
        default="no_drafts",
        description="no_drafts | new_only | shorter_period",
    )


class ConnectImportEstimateOut(BaseModel):
    draft_count: int
    estimated_tokens: int
    estimated_credit_cents: int
    wallet_balance_cents: int


class ConnectImportPublish(BaseModel):
    item_ids: list[str] = Field(default_factory=list)
    all: bool = False


class ServiceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    category: str = Field("Custom", min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    is_offered: bool = True
    source: str = Field("custom", pattern="^(custom|google)$")
    # A service the merchant typed is a choice by definition. A catalogue
    # entry starts undeclared and is published when the merchant picks it.
    declared: bool = True


class ServiceUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    category: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    is_offered: bool | None = None
    # Declaring a catalogue entry publishes it to Google; undeclaring it
    # removes it from the profile on the next push.
    declared: bool | None = None


class ServiceResponse(BaseModel):
    id: str
    channel_id: str
    name: str
    category: str
    description: str | None
    is_offered: bool
    source: str
    declared: bool = False
    # Whether the service list reached Google, and why it did not when it
    # did not. The local row is kept either way.
    google_pushed: bool | None = None
    google_error: str | None = None


class ChannelMessageSend(BaseModel):
    content: str = Field(..., min_length=1, max_length=10000)
    content_type: str = "text"
    # Required to send. The channel alone doesn't identify a recipient - a
    # WhatsApp number serves every customer on it.
    contact_phone: str = Field(..., min_length=1, max_length=32)
    contact_name: str | None = Field(None, max_length=120)


class InteractiveSend(BaseModel):
    """WhatsApp interactive message: reply buttons, a list, or a CTA link.

    The payload is validated again by ``meta.interactive`` (Meta's limits are
    hard errors), but these constraints catch obvious mistakes at the door.
    A tap comes back as a normal inbound text message with the button title.
    """

    contact_phone: str = Field(..., min_length=1, max_length=32)
    contact_name: str | None = Field(None, max_length=120)
    kind: str = Field(..., pattern="^(buttons|list|cta)$")
    body: str = Field(..., min_length=1, max_length=1024)
    header: str | None = Field(None, max_length=60)
    footer: str | None = Field(None, max_length=60)
    # buttons
    buttons: list[str] | None = Field(None, max_length=3)
    # list
    button_text: str | None = Field(None, max_length=20)
    sections: list[dict] | None = None
    # cta
    display_text: str | None = Field(None, max_length=20)
    url: str | None = Field(None, max_length=2000)


class QrCodeCreate(BaseModel):
    """Create a WhatsApp short link + QR image for this number."""

    prefilled_message: str = Field(..., min_length=1, max_length=140)
    image_format: str = Field("PNG", pattern="^(PNG|SVG)$")


class ChannelMessageResponse(BaseModel):
    id: str
    channel_id: str
    platform_message_id: str | None = None
    direction: str
    content: str
    content_type: str
    status: str
    error: str | None = None
    contact_phone: str | None = None
    contact_name: str | None = None
    # The wamid this message quotes, when it is a contextual reply.
    reply_to_message_id: str | None = None
    # Local removal marker. The content is intentionally blank in the API.
    deleted_at: str | None = None
    deleted: bool = False
    # Set on an old failed row after a successful Resend; points at the sent
    # replacement. Non-null means history — the bubble offers no Resend action.
    superseded_by_message_id: str | None = None
    # Authenticated attachment route; never a public storage URL.
    media_url: str | None = None
    media_mime_type: str | None = None
    media_filename: str | None = None
    created_at: str


class ThreadContextOut(BaseModel):
    """The newest stored summary of one conversation."""

    summary: str
    message_count: int
    # mode_change | resolve | escalation | periodic | manual
    reason: str
    created_at: str


class ThreadStateOut(BaseModel):
    mode: str = "ai"
    mode_changed_at: str | None = None
    # "system" for the automatic escalation, otherwise the acting user id or
    # "human_reply". The UI uses it to say why the AI stopped.
    mode_changed_by: str | None = None
    context: ThreadContextOut | None = None
    # Meta's 24h customer-service window. False means a free-form reply will be
    # rejected and only an approved template can reach the customer.
    reply_window_open: bool = False
    # Consent basis for templates (NULL = none recorded).
    opt_in_at: str | None = None
    opt_in_source: str | None = None
    opted_out: bool = False
    # Escalation clock (BUG-4). Stored on the lead, not the thread: the mode
    # says the AI is muted, these say why and until when. Without them a long
    # automatic-escalation window is indistinguishable from a hung bot.
    priority: str = "normal"
    ai_miss_count: int = 0
    # Canonical lead label, refreshed with the thread state so the header is
    # correct even when the list row predates the capture.
    lead_category: str | None = None
    # Who owns the conversation. NULL means nobody claimed it yet.
    assigned_to: str | None = None
    assigned_at: str | None = None
    assignee_name: str | None = None
    priority_since: str | None = None
    escalated_at: str | None = None
    escalation_reminder_at: str | None = None
    handover_sent_at: str | None = None
    # Derived from priority_since + the tenant's escalation_resume_hours, the
    # same arithmetic run_resume_sweep uses. NULL unless the lead is escalated.
    resume_at: str | None = None
    escalation_resume_hours: int = 24
    # Provider-side WhatsApp block, mirrored after the last successful action.
    blocked_at: str | None = None
    blocked_by: str | None = None


class ChannelMessageListResponse(BaseModel):
    messages: list[ChannelMessageResponse]
    total: int
    # Cursor for the page older than `messages[0]`; null when the client has
    # reached the start of the conversation.
    next_cursor: str | None = None
    # Conversation-level state that the thread view needs on open: who owns
    # the conversation and the newest summary. Optional so the channel-level
    # message endpoint keeps working unchanged.
    thread: ThreadStateOut | None = None


class InboxThread(BaseModel):
    """One customer conversation on one channel.

    `key` is the frontend's stable identifier: the contact's phone, or
    `unknown` for rows written before contact_phone existed. Those unattributed
    rows are collected into a single catch-all thread rather than discarded —
    the text is real even when the sender is not recoverable.
    """

    key: str
    contact_phone: str | None = None
    display_name: str | None = None
    username: str | None = None
    avatar_url: str | None = None
    channel_id: str
    channel_name: str | None = None
    platform: str | None = None
    last_message: str
    last_message_at: str
    # Latest inbound message timestamp. Meta's 24h reply window is measured
    # from the customer's last message, not from an outbound reply.
    last_inbound_at: str | None = None
    last_direction: str
    message_count: int
    category: str | None = None
    priority: str | None = None
    # Canonical lead label for this conversation (wholesale | retail | booking
    # | quote | support | info), when a lead exists. Separate from `category`
    # above, which is the per-message conversation category (complaint, ...).
    lead_category: str | None = None
    # The human owner. The inbox "mine" filter reads assigned_to; the name is
    # denormalised into the response so a row renders without a second fetch.
    assigned_to: str | None = None
    assigned_at: str | None = None
    assignee_name: str | None = None
    # Who answers this conversation: "ai" (default) or "human". "human" means
    # the AI is muted, whoever set it.
    mode: str = "ai"
    mode_changed_at: str | None = None
    mode_changed_by: str | None = None
    # Whether the conversation needs a human now — urgent/high priority
    # or a complaint. Derived from the two fields above, so it means the
    # same thing for a WhatsApp thread and a Google review.
    important: bool = False
    # False for conversations that cannot be answered from the inbox —
    # a Google review is a public post answered through the review-reply
    # flow, and an unattributed thread has nobody to send to.
    can_reply: bool = True
    # Inbound messages with no outbound reply after them. Computed per thread so
    # the badge matches the conversation the user is about to open.
    unread: int = 0
    # Soft-archive flag (server-persisted). False/absent = active thread.
    archived: bool = False
    # Soft-pin flag (server-persisted). False/absent = not pinned.
    pinned: bool = False
    is_unknown: bool = False


class InboxThreadListResponse(BaseModel):
    threads: list[InboxThread]
    total: int
    next_cursor: str | None = None


class InboxSendRequest(BaseModel):
    channel_id: str = Field(..., min_length=1)
    contact_phone: str = Field(..., min_length=1, max_length=32)
    contact_name: str | None = Field(None, max_length=120)
    content: str = Field(..., min_length=1, max_length=10000)
    # Our ChannelMessage id; the service resolves it to the provider wamid
    # inside the same conversation before sending.
    reply_to_message_id: str | None = Field(None, max_length=36)


class InboxReactionRequest(BaseModel):
    # Empty removes this business's reaction.
    emoji: str = Field("", max_length=16)


class InboxLocationSendRequest(BaseModel):
    channel_id: str = Field(..., min_length=1)
    contact_phone: str = Field(..., min_length=1, max_length=32)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    name: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=500)


class InboxContactSendRequest(BaseModel):
    channel_id: str = Field(..., min_length=1)
    contact_phone: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=120)
    phone: str = Field(..., min_length=7, max_length=32)
    email: str | None = Field(None, max_length=200)


class InboxSendResponse(BaseModel):
    message: ChannelMessageResponse
    # False means the row is stored as failed; `error` explains why. The UI
    # shows that rather than pretending the message went out.
    sent: bool
    error: str | None = None


class InboxResendResponse(InboxSendResponse):
    """Resend outcome: the new sent bubble plus the old failed row history."""

    # Always the original failed row; on success it carries
    # superseded_by_message_id pointing at `message`.
    previous_message: ChannelMessageResponse


class AutoReplyConfigUpdate(BaseModel):
    enabled: bool | None = None
    tone: str | None = Field(None, description="friendly, professional, apologetic, playful, ...")
    databank_id: str | None = Field(None, description="Databank linked for grounding; null to unlink")
    databank_grounding: bool | None = Field(None, description="Retrieve databank passages for each inbound message and ground the reply in them; default on")
    min_rating_auto: int | None = Field(None, ge=1, le=5, description="Ratings below this are queued for approval")
    model: str | None = Field(None, description="LLM catalog model id from the enabled list; empty string resets to tenant default")
    approval_mode: str | None = Field(None, pattern="^(auto|approval)$", description="auto = post above threshold; approval = all replies wait for human approval")
    edited_review_autopost: bool | None = Field(None, description="Auto-post the follow-up reply when a reviewer edits an already-answered review (still gated by approval_mode and min_rating_auto); default waits for approval")
    custom_instructions: str | None = Field(None, max_length=2000, description="Brand voice / house rules injected into every reply prompt; empty to clear")
    dialect: str | None = Field(None, max_length=30, description="Arabic dialect catalog code or 'auto'")
    reply_language: str | None = Field(None, pattern="^(match|en|ar|ur|ur-Latn)$", description="match = reply in the review's language; en/ar/ur = force a language")
    promo_product_mentions: bool | None = Field(None, description="Allow promotional product mentions in replies")
    promo_links: bool | None = Field(None, description="Allow promotional links in replies")
    promo_only_relevant: bool | None = Field(None, description="Only promote when relevant to the review")
    promo_max_ctas: int | None = Field(None, ge=0, le=5, description="Maximum promotional CTAs per reply")
    handoff_link_enabled: bool | None = Field(None, description="Offer reviewers a WhatsApp link: a ticket-code handoff for problems, or a generic sales link for pricing/plan questions. Note: the link makes your WhatsApp number public on the listing")
    handoff_code_ttl_days: int | None = Field(
        None, ge=1, le=30,
        description="Lifetime (days) of a handoff code before it expires. The wa.me link prefills this code, so the link expires with it. Default 1.",
    )


class AutoReplyConfigResponse(BaseModel):
    channel_id: str
    enabled: bool
    tone: str
    databank_id: str | None
    databank_grounding: bool = True
    min_rating_auto: int
    model: str | None = Field(None, description="Explicit model choice; null = tenant default from enabled models")
    approval_mode: str = "auto"
    edited_review_autopost: bool = False
    custom_instructions: str | None = None
    dialect: str = "auto"
    reply_language: str = "match"
    promo_product_mentions: bool = False
    promo_links: bool = False
    promo_only_relevant: bool = True
    promo_max_ctas: int = 1
    handoff_link_enabled: bool = True
    # Effective state: true only when the opt-in is on and WhatsApp is connected.
    handoff_link_active: bool = False
    handoff_code_ttl_days: int = 1


class ReviewReplyResponse(BaseModel):
    id: str
    channel_id: str
    review_id: str
    rating: int
    review_text: str | None
    reviewer_name: str | None
    reply_text: str
    status: str
    # Google's moderation state: "pending" | "approved" | "rejected" | null.
    google_reply_state: str | None = None
    generation_attempt: int = 1
    error: str | None
    created_at: str
    review_url: str | None = None


class ReviewReplyListResponse(BaseModel):
    replies: list[ReviewReplyResponse]
    pending: int


class ReviewReplyGenerate(BaseModel):
    """Request to draft a reply for a review that has no reply row yet."""

    review_id: str = Field(..., min_length=1, max_length=500)
    rating: int = Field(..., ge=1, le=5)
    review_text: str | None = Field(None, max_length=4000)
    reviewer_name: str | None = Field(None, max_length=255)
    custom_text: str | None = Field(
        None,
        max_length=2000,
        description="Merchant-typed reply text; when provided the LLM is skipped",
    )


class ReviewReplyEdit(BaseModel):
    reply_text: str = Field(..., min_length=1, max_length=4000)


class LeadOut(BaseModel):
    id: str
    channel_id: str
    platform: str
    contact_id: str
    contact_name: str | None = None
    contact_username: str | None = None
    language: str = "en"
    intent: str | None = None
    # Canonical label: wholesale | retail | booking | quote | support | info.
    category: str | None = None
    request: str | None = None
    # From contact_profiles when a cached avatar exists — temporary CDN
    # URL, refreshed on inbound traffic like the inbox's.
    avatar_url: str | None = None
    summary: str | None = None
    stage: str
    # Ticket identity: the lead row IS the ticket; stage is the sales view.
    ticket_number: str | None = None
    ticket_status: str = "new"
    ticket_kind: str = "whatsapp_general"
    resolved_at: str | None = None
    phone_number: str | None = None
    phone_status: str | None = None
    opt_out: bool = False
    next_action_at: str | None = None
    # "normal" | "important". Set by the backend when the AI could not resolve
    # the thread and a human has been emailed. Stored and indexed, so the
    # board can sort and filter on it.
    priority: str = "normal"
    ai_miss_count: int = 0
    priority_since: str | None = None
    thread_key: str | None = None
    # Who owns the lead (mirrored from the conversation thread).
    assigned_to: str | None = None
    assigned_at: str | None = None
    assignee_name: str | None = None
    last_message_at: str | None = None
    created_at: str
    updated_at: str


class LeadListResponse(BaseModel):
    leads: list[LeadOut]
    total: int


class LeadUpdate(BaseModel):
    stage: str | None = Field(None, pattern="^(new|qualified|follow_up|converted|lost)$")
    category: str | None = Field(
        None, pattern="^(wholesale|retail|booking|quote|support|info)$"
    )
    summary: str | None = Field(None, max_length=2000)


class LeadSettingsOut(BaseModel):
    """The tenant's follow-up knobs, normalized (clamped) — what the
    engine actually uses, so the UI can't show an out-of-range value."""

    enabled: bool
    first_nudge_minutes: int
    second_followup_hours: int
    final_followup_hours: int
    max_attempts: int
    quiet_start_hour: int
    quiet_end_hour: int
    timezone: str
    # Escalation knobs, same normalised/clamped contract as the rest.
    escalation_threshold: int
    escalation_resume_hours: int
    escalation_reminder_hours: int
    escalation_emails: list[str]
    # Pending-leads digest (optional, account-wide).
    digest_enabled: bool
    digest_hour: int
    digest_max_leads: int
    # Per-tenant stage rule: which canonical categories auto-qualify a lead.
    qualified_categories: list[str] = []
    review_issue_subcategories: list[str] = []


class LeadSettingsUpdate(BaseModel):
    """Partial update. Types only here — the safe value envelope is
    normalize_lead_settings's clamps (single source of truth), so an
    out-of-range input is clamped, not rejected."""

    enabled: bool | None = None
    first_nudge_minutes: int | None = None
    second_followup_hours: int | None = None
    final_followup_hours: int | None = None
    max_attempts: int | None = None
    quiet_start_hour: int | None = None
    quiet_end_hour: int | None = None
    timezone: str | None = Field(None, max_length=64)
    escalation_threshold: int | None = None
    escalation_resume_hours: int | None = None
    escalation_reminder_hours: int | None = None
    escalation_emails: list[str] | None = Field(None, max_length=10)
    digest_enabled: bool | None = None
    digest_hour: int | None = None
    digest_max_leads: int | None = None
    qualified_categories: list[str] | None = Field(None, max_length=6)
    review_issue_subcategories: list[str] | None = Field(None, max_length=40)

# -- Google Business Profile location media (gallery) -------------

_GOOGLE_MEDIA_CATEGORIES = (
    "COVER|PROFILE|LOGO|EXTERIOR|INTERIOR|PRODUCT|AT_WORK|"
    "FOOD_AND_DRINK|MENU|COMMON_AREA|ROOMS|TEAMS|ADDITIONAL"
)


class GoogleMediaItemOut(BaseModel):
    name: str = ""
    mediaFormat: str | None = None
    category: str | None = None
    googleUrl: str | None = None
    thumbnailUrl: str | None = None
    sourceUrl: str | None = None
    description: str | None = None
    createTime: str | None = None
    dimensions: dict | None = None
    insights: dict | None = None


class GoogleMediaListOut(BaseModel):
    media: list[GoogleMediaItemOut] = Field(default_factory=list)
    nextPageToken: str | None = None
    totalMediaItemCount: int | None = None


class GoogleMediaCreateOut(BaseModel):
    media: GoogleMediaItemOut
    created: bool = True


class GoogleMediaDeleteOut(BaseModel):
    deleted: bool = True
    name: str
