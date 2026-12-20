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
