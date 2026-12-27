"""Schemas and validation for the Sayvors audit webhook."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AuditContactIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=3, max_length=320)
    mobile: str = Field(min_length=3, max_length=40)
    locale: str = Field(default="en", max_length=8)


class AuditBusinessIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    place_id: str | None = Field(default=None, max_length=255)
    no_business_yet: bool = False
    gmaps_link: str | None = Field(default=None, max_length=1000)


class AuditSourceIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    page: str | None = Field(default=None, max_length=1000)
    user_agent: str | None = Field(default=None, max_length=1000)
    ip: str | None = Field(default=None, max_length=128)


class AuditWebhookIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event: str = Field(default="audit.requested", max_length=64)
    received_at: datetime | None = None
    contact: AuditContactIn
    business: AuditBusinessIn = Field(default_factory=AuditBusinessIn)
    source: AuditSourceIn = Field(default_factory=AuditSourceIn)

    def as_raw(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
