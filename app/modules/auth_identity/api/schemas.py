"""Pydantic v2 DTOs for auth_identity (Create/Update/Read/InDB)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.permissions import UserRole


class RefreshRequest(BaseModel):
    """Refresh token rotation request."""

    refresh_token: str = Field(min_length=10)


class TokenPairRead(BaseModel):
    """Issued JWT access and refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105
    role: str


class UserCreate(BaseModel):
    """Invite a person; they can then sign in with this Google email."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=150, pattern=r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
    full_name: str = Field(default="", max_length=200)
    role: UserRole = UserRole.AGENT


class UserUpdate(BaseModel):
    """Partial user update payload (Admin). Email is fixed once the person has signed in."""

    model_config = ConfigDict(extra="forbid")

    email: str | None = Field(
        default=None, max_length=150, pattern=r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$"
    )
    full_name: str | None = Field(default=None, max_length=200)
    role: UserRole | None = None
    is_active: bool | None = None
    timezone: str | None = Field(default=None, max_length=64)


class UserRead(BaseModel):
    """Public/API representation of a user."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    full_name: str
    avatar_url: str
    phone: str
    job_title: str
    about: str
    role: str
    is_active: bool
    is_system_bot: bool
    timezone: str
    created_at: datetime
    updated_at: datetime
