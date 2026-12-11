"""Pydantic v2 DTOs for auth_identity (Create/Update/Read/InDB)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.permissions import UserRole
from app.shared.constants import DEFAULT_TIMEZONE


class LoginRequest(BaseModel):
    """JSON login payload."""

    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=256)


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
    """Create a user account."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=2, max_length=150)
    password: str = Field(min_length=6, max_length=256)
    email: str = Field(default="", max_length=254)
    full_name: str = Field(default="", max_length=200)
    role: UserRole = UserRole.AGENT
    timezone: str = Field(default=DEFAULT_TIMEZONE, max_length=64)


class UserUpdate(BaseModel):
    """Partial user update payload."""

    model_config = ConfigDict(extra="forbid")

    email: str | None = Field(default=None, max_length=254)
    full_name: str | None = Field(default=None, max_length=200)
    role: UserRole | None = None
    is_active: bool | None = None
    timezone: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, min_length=6, max_length=256)  # admin reset


class UserRead(BaseModel):
    """Public/API representation excluding password hashes."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    full_name: str
    role: str
    is_active: bool
    is_system_bot: bool
    timezone: str
    created_at: datetime
    updated_at: datetime


class UserInDB(UserRead):
    """Internal representation including hashed password."""

    hashed_password: str
