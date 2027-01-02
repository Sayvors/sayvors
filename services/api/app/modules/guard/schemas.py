"""Pydantic schemas for the Sayvors Guard API."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class GuardLocationOut(BaseModel):
    channel_id: str
    location_id: str
    name: str
    status: str
    monitor_enabled: bool
    last_checked_at: datetime | None = None
    next_check_at: datetime | None = None
    last_changed_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    change_count: int = 0
    open_changes: int = 0
    performance: dict[str, Any] | None = None
    has_snapshot: bool = False
    fields: dict[str, Any] | None = None


class GuardModeOut(BaseModel):
    enabled: bool
    monitored_locations: int = 0
    total_locations: int = 0
    all_locations_enabled: bool = False


class GuardModeIn(BaseModel):
    enabled: bool


class GuardLocationsOut(BaseModel):
    items: list[GuardLocationOut]
    total: int
    mode: GuardModeOut = Field(default_factory=lambda: GuardModeOut(enabled=False))


class GuardChangeOut(BaseModel):
    id: str
    channel_id: str
    location_id: str
    field: str
    label: str
    old_value: Any = None
    new_value: Any = None
    source: str
    detected_at: datetime
    acknowledged_at: datetime | None = None
    acknowledged_by: str | None = None
    restored_at: datetime | None = None
    restored_by: str | None = None
    restore_request_id: str | None = None
    restorable: bool = False


class GuardChangesOut(BaseModel):
    items: list[GuardChangeOut]
    total: int
    limit: int
    offset: int


class GuardMonitorIn(BaseModel):
    monitor_enabled: bool


class GuardAcknowledgeIn(BaseModel):
    change_ids: list[str] = Field(min_length=1, max_length=100)


class GuardRestoreIn(BaseModel):
    change_ids: list[str] = Field(min_length=1, max_length=20)
    idempotency_key: str | None = Field(default=None, max_length=80)


class GuardRestoreOut(BaseModel):
    request_id: str
    status: str
    kind: str
    kind_label: str
    created: bool
    title: str
    approvals_url: str


class GuardCheckOut(BaseModel):
    channel_id: str
    location_id: str
    changed: int = 0
    fields: list[str] = []
    baseline: bool = False
    concurrent: bool = False
    last_checked_at: datetime | None = None
    performance: dict[str, Any] | None = None
    alert_ids: list[str] = []


class GuardBrandOut(BaseModel):
    id: str
    name: str
    region_code: str
    center_lat: float | None = None
    center_lng: float | None = None
    radius_meters: int
    official_domains: list[str] = []
    approved_domains: list[str] = []
    website_scan_enabled: bool = True
    region_codes: list[str] = []
    region_codes_auto: bool = True
    official_domains_auto: bool = True
    alert_email: str | None = None
    scan_enabled: bool = True
    scan_interval_hours: int = 12
    last_scan_at: datetime | None = None
    next_scan_at: datetime | None = None
    last_scan_error: str | None = None
    consecutive_failures: int = 0
    places_configured: bool = False
    free_fallback_enabled: bool = True
    website_scan_available: bool = True
    media_scan_available: bool = True


class GuardBrandKeywordOut(BaseModel):
    id: str
    keyword: str
    language: str | None = None
    enabled: bool = True
    created_at: datetime


class GuardWhitelistLocationOut(BaseModel):
    id: str
    place_id: str
    channel_id: str | None = None
    official_name: str | None = None
    official_phone: str | None = None
    official_website: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    source: str
    is_active: bool = True
    validation_status: str = "unchecked"
    last_validated_at: datetime | None = None
    removable: bool = False


class GuardWhitelistValidationItemOut(BaseModel):
    id: str
    place_id: str
    status: str
    resolved_name: str | None = None
    moved_place_id: str | None = None


class GuardWhitelistValidationOut(BaseModel):
    checked: int = 0
    counts: dict[str, int] = {}
    items: list[GuardWhitelistValidationItemOut] = []


class GuardBrandScanAlertOut(BaseModel):
    id: str | None = None
    type: str | None = None
    place_id: str | None = None
    name: str | None = None


class GuardBrandScanHistoryOut(BaseModel):
    id: str
    source: str
    status: str
    queries: int = 0
    candidates: int = 0
    website_queries: int = 0
    website_candidates: int = 0
    alerts_created: int = 0
    alerts: list[GuardBrandScanAlertOut] = []
    error: str | None = None
    website_error: str | None = None
    website_review: list[dict[str, Any]] = []
    media_checked: int = 0
    media_baselined: int = 0
    media_flagged: int = 0
    media_error: str | None = None
    created_at: datetime


class GuardBrandScanDetailOut(BaseModel):
    id: str
    brand_id: str
    brand_name: str
    source: str
    status: str
    queries: int = 0
    candidates: int = 0
    website_queries: int = 0
    website_candidates: int = 0
    alerts_created: int = 0
    alerts: list[GuardAlertOut] = []
    error: str | None = None
    website_error: str | None = None
    website_review: list[dict[str, Any]] = []
    media_checked: int = 0
    media_baselined: int = 0
    media_flagged: int = 0
    media_error: str | None = None
    candidate_log: dict[str, Any] = {}
    created_at: datetime


class GuardAlertsSummaryOut(BaseModel):
    total: int = 0
    open: int = 0
    open_fake: int = 0
    open_tampered: int = 0
    open_website: int = 0
    open_media: int = 0


class GuardDetectedDefaultsOut(BaseModel):
    region_codes: list[str] = []
    official_domains: list[str] = []


class GuardBrandOverviewOut(BaseModel):
    brand: GuardBrandOut
    detected: GuardDetectedDefaultsOut = GuardDetectedDefaultsOut()
    keywords: list[GuardBrandKeywordOut] = []
    whitelist: list[GuardWhitelistLocationOut] = []
    scans: list[GuardBrandScanHistoryOut] = []
    alerts_summary: GuardAlertsSummaryOut


class GuardBrandUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    region_code: str | None = Field(default=None, max_length=8)
    center_lat: float | None = None
    center_lng: float | None = None
    radius_meters: int | None = Field(default=None, ge=1000, le=50000)
    official_domains: list[str] | None = Field(default=None, max_length=20)
    approved_domains: list[str] | None = Field(default=None, max_length=50)
    website_scan_enabled: bool | None = None
    region_codes: list[str] | None = Field(default=None, max_length=20)
    alert_email: str | None = Field(default=None, max_length=254)
    scan_enabled: bool | None = None
    scan_interval_hours: int | None = Field(default=None, ge=1, le=168)


class GuardBrandKeywordIn(BaseModel):
    keyword: str = Field(min_length=1, max_length=160)
    language: str | None = Field(default=None, max_length=8)


class GuardWhitelistLocationIn(BaseModel):
    place_id: str = Field(min_length=1, max_length=255)
    official_name: str | None = Field(default=None, max_length=255)
    official_phone: str | None = Field(default=None, max_length=40)
    official_website: str | None = Field(default=None, max_length=500)
    address: str | None = Field(default=None, max_length=1000)
    lat: float | None = None
    lng: float | None = None


class GuardAlertOut(BaseModel):
    id: str
    alert_type: str
    status: str
    place_id: str
    channel_id: str | None = None
    guard_change_id: str | None = None
    listing_name: str | None = None
    address: str | None = None
    google_maps_uri: str | None = None
    website_url: str | None = None
    report_url: str
    detected_value: dict[str, Any] = {}
    expected_value: dict[str, Any] = {}
    severity: str
    confidence: float | None = None
    source: str
    source_keyword: str | None = None
    scan_id: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    alerted_at: datetime | None = None
    reported_at: datetime | None = None
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    notes: str | None = None
    submitted_at: datetime | None = None
    case_id: str | None = None
    submission_channel: str | None = None
    outcome: str | None = None


class GuardReportGuideFieldOut(BaseModel):
    key: str
    label: str
    value: str
    hint: str | None = None
    multiline: bool = False
    copyable: bool = True


class GuardReportGuideOut(BaseModel):
    alert_id: str
    alert_type: str
    brand_name: str
    listing_name: str | None = None
    category: str
    category_reason: str
    form_url: str
    maps_url: str | None = None
    fields: list[GuardReportGuideFieldOut] = []
    explanation: str
    checklist: list[str] = []
    notes: list[str] = []


class GuardAlertsOut(BaseModel):
    items: list[GuardAlertOut]
    total: int
    limit: int
    offset: int


class GuardAlertStatusIn(BaseModel):
    status: str = Field(pattern="^(REPORTED|RESOLVED|IGNORED)$")
    notes: str | None = Field(default=None, max_length=1000)


class GuardAlertCaseIn(BaseModel):
    case_id: str | None = Field(default=None, max_length=120)
    submission_channel: str | None = Field(
        default=None,
        pattern=(
            "^(google_redressal|google_maps_edit|safe_browsing|registrar|"
            "extortion_form|other)$"
        ),
    )
    outcome: str | None = Field(
        default=None,
        pattern="^(pending|accepted|rejected|resolved|no_response)$",
    )
    submitted: bool = False
    notes: str | None = Field(default=None, max_length=1000)


class GuardEvidencePacketMapsRowOut(BaseModel):
    role: str
    place_id: str = ""
    name: str = ""
    url: str


class GuardEvidencePacketRecheckOut(BaseModel):
    weeks: int
    due_at: str
    label: str


class GuardEvidencePacketOut(BaseModel):
    alert_id: str
    alert_type: str
    brand_name: str = ""
    locale: str = "en"
    generated_at: str
    complaint_text: str = ""
    form_url: str = ""
    fields: list[GuardReportGuideFieldOut] = []
    maps_urls: list[GuardEvidencePacketMapsRowOut] = []
    maps_urls_csv: str = ""
    manifest: dict[str, Any] = {}
    submission_log: dict[str, Any] = {}
    recheck_reminders: list[GuardEvidencePacketRecheckOut] = []
    checklist: list[str] = []
    notes: list[str] = []


class GuardAlertsBulkStatusIn(BaseModel):
    alert_ids: list[str] = Field(min_length=1, max_length=200)
    status: str = Field(pattern="^(REPORTED|RESOLVED)$")
    notes: str | None = Field(default=None, max_length=1000)


class GuardAlertsBulkWhitelistIn(BaseModel):
    alert_ids: list[str] = Field(min_length=1, max_length=200)


class GuardAlertsBulkOut(BaseModel):
    updated: int = 0
    skipped: int = 0


class GuardBrandScanNowOut(BaseModel):
    configured: bool = True
    brand_id: str | None = None
    scan_id: str | None = None
    queries: int = 0
    candidates: int = 0
    website_queries: int = 0
    website_candidates: int = 0
    website_suppressed: int = 0
    media_checked: int = 0
    media_baselined: int = 0
    media_flagged: int = 0
    media_error: str | None = None
    alerts_created: int = 0
    alerts: list[dict[str, Any]] = []
    website_error: str | None = None
    reason: str | None = None
