"""Pydantic v2 DTOs for CRM."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# Matches the Numeric(12, 2) money columns, so bad amounts are a 422 instead of a DB error.
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
# ISO 4217 code; free text here let "inr", "Rs" and "INR" split the totals.
CurrencyCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")
]
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ServiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)


class ServiceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    is_active: bool


LifecycleStage = Literal["lead", "prospect", "customer", "vip", "churned"]


class CustomerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    job_title: str = ""
    company: str = ""
    industry: str = ""
    country: str = ""
    lifecycle_stage: LifecycleStage = "lead"
    tags: str = ""
    email: str = ""
    phone: str = ""
    instagram_username: str = ""
    website: str = ""
    notes: str = ""
    source: str = "manual"


class CustomerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    job_title: str | None = None
    company: str | None = None
    industry: str | None = None
    country: str | None = None
    lifecycle_stage: LifecycleStage | None = None
    tags: str | None = None
    email: str | None = None
    phone: str | None = None
    instagram_username: str | None = None
    website: str | None = None
    notes: str | None = None


class CustomerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    job_title: str
    company: str
    industry: str
    country: str
    lifecycle_stage: str
    tags: str
    email: str
    phone: str
    instagram_username: str
    website: str
    notes: str
    source: str
    drive_folder_id: str
    drive_folder_url: str
    created_at: datetime


class CustomerFactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: str = "note"
    text: str = Field(min_length=1)
    importance: int = Field(default=2, ge=1, le=3)
    key: str = ""


class CustomerFactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer_id: int
    kind: str
    text: str
    importance: int
    key: str
    added_by_ai: bool
    resolved_at: datetime | None
    created_at: datetime


class LeadInquiryCreate(BaseModel):
    """Public or internal lead capture payload creating/deduping Customer + Opportunity."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    customer_name: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=240)
    email: str = ""
    phone: str = ""
    company: str = ""
    details: str = ""
    estimated_value: Money = Decimal("0.00")
    currency: CurrencyCode = "INR"
    service_id: int | None = None
    next_follow_up: date | None = None


class PublicLeadAck(BaseModel):
    """Anonymous callers only get the inquiry reference back, never internal ids."""

    status: str = "ok"
    inquiry_id: str
    message: str = "Thank you! Your inquiry has been received. We will get back to you shortly."


class OpportunityStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["new", "contacted", "qualified", "proposal", "won", "lost"]
    won_value: Money | None = None
    lost_reason: str = Field(default="", max_length=120)


class OpportunityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    reference: str
    customer_id: int
    service_id: int | None
    title: str
    details: str
    estimated_value: Decimal
    won_value: Decimal | None
    currency: str
    status: str
    source: str
    next_follow_up: date | None
    created_at: datetime


class MeetingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    customer_id: int | None = None
    opportunity_id: int | None = None
    start_at: datetime
    end_at: datetime
    timezone: str = "Asia/Kolkata"
    location: str = ""
    attendees: list[str] = Field(default_factory=list)
    sync_to_google: bool = True
    with_google_meet: bool = True

    @field_validator("attendees")
    @classmethod
    def _valid_emails(cls, v: list[str]) -> list[str]:
        cleaned = [e.strip().lower() for e in v if e.strip()]
        for email in cleaned:
            if not _EMAIL_RE.match(email):
                raise ValueError(f"{email!r} is not a valid email.")
        return cleaned

    @model_validator(mode="after")
    def _tz_aware(self) -> Self:
        try:
            tz = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown timezone {self.timezone!r}.") from None
        # Naive times are wall-clock in the meeting's timezone. Store UTC: SQLite drops the offset.
        self.start_at = (self.start_at.replace(tzinfo=self.start_at.tzinfo or tz)).astimezone(UTC)
        self.end_at = (self.end_at.replace(tzinfo=self.end_at.tzinfo or tz)).astimezone(UTC)
        return self


class MeetingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    description: str
    customer_id: int | None
    opportunity_id: int | None
    start_at: datetime
    end_at: datetime
    timezone: str
    location: str
    attendees_json: list[str]
    status: str
    google_event_id: str
    google_event_url: str
    meet_url: str
    sync_error: str
    created_at: datetime


class TranscriptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    raw_text: str = Field(min_length=1)
    source: str = "manual"
    summary: str = ""
    language: str = "en"


class TranscriptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    meeting_id: int
    source: str
    raw_text: str
    segments_json: list[dict[str, Any]]
    summary: str
    language: str
    created_at: datetime


class ProposalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    opportunity_id: int
    amount: Money
    currency: CurrencyCode | None = None  # defaults to the opportunity's currency
    valid_until: date | None = None
    document_url: str = ""
    notes: str = ""


class ProposalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    opportunity_id: int
    status: str
    amount: Decimal
    currency: str
    valid_until: date | None
    document_url: str
    created_at: datetime


class MilestoneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    opportunity_id: int
    amount: Money
    currency: CurrencyCode | None = None  # defaults to the opportunity's currency
    due_date: date | None = None
    invoice_number: str = ""


class MilestoneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    opportunity_id: int
    status: str
    amount: Decimal
    currency: str
    due_date: date | None
    invoice_number: str
    paid_at: datetime | None
    created_at: datetime
