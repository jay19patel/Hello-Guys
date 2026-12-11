"""Pydantic v2 DTOs for google_workspace."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class GoogleCredentialsConfigure(BaseModel):
    """Admin configuration payload for Google OAuth2 credentials."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=4, max_length=255)
    client_secret: str = Field(default="", max_length=500)
    calendar_id: str = "primary"
    root_folder_id: str = ""
    refresh_token: str | None = None
    email: str = ""


class GoogleStatusRead(BaseModel):
    """Public/admin status of Google Workspace connection (no decrypted secrets)."""

    is_connected: bool
    email: str
    calendar_id: str
    root_folder_id: str
    scopes: list[str]
    connected_at: datetime | None
    last_error: str


class GoogleAuthUrlRead(BaseModel):
    """OAuth authorization URL returned to start PKCE connect flow."""

    auth_url: str


class GoogleConnectionTestRead(BaseModel):
    """Live OAuth2 + Calendar connectivity check result."""

    ok: bool
    email: str = ""
    calendar_id: str = ""
    calendar_summary: str = ""
    latency_ms: int = 0
    error: str = ""


class CalendarEventCreate(BaseModel):
    """Create Google Calendar event with optional Google Meet link."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    start_at: datetime
    end_at: datetime
    timezone_name: str = "Asia/Kolkata"
    attendees: list[str] = Field(default_factory=list)
    with_google_meet: bool = True


class CalendarEventCreatedRead(BaseModel):
    """Created Calendar + Google Meet result."""

    google_event_id: str
    google_event_url: str
    meet_url: str


class SheetCreateRequest(BaseModel):
    """Create a new Google Spreadsheet."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    sheet_names: list[str] = Field(default_factory=lambda: ["Sheet1"])
    headers: list[str] = Field(default_factory=list)
    customer_id: int | None = None


class SheetAppendRequest(BaseModel):
    """Append rows to a Google Sheet."""

    model_config = ConfigDict(extra="forbid")

    range_name: str = "Sheet1!A1"
    rows: list[list[Any]]


class GoogleFileRead(BaseModel):
    """Indexed Google Drive/Sheet/Doc record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_id: int | None
    kind: str
    google_id: str
    name: str
    url: str
    shared_with_json: list[str]
    created_at: datetime


class DriveDocCreateRequest(BaseModel):
    """Create a Google Doc in Drive."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    customer_id: int | None = None
    parent_folder_id: str | None = None


class DriveShareRequest(BaseModel):
    """Share a Google file/sheet with an email."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    role: Literal["reader", "commenter", "writer"] = "reader"
