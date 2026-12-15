"""Pydantic v2 DTOs for channels."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.channels.services.meta_inspector import (
    InstagramMediaItem,
    InstagramProfileData,
)


class ChannelGlobalConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_name: str | None = None
    verify_token: str | None = None
    app_secret: str | None = None
    graph_api_version: str | None = None


class ChannelGlobalConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    app_name: str
    verify_token: str
    graph_api_version: str
    signature_failures: int


class ChannelAccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    platform: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=140)
    external_account_id: str = Field(min_length=1, max_length=160)
    access_token: str = ""
    verify_token: str = ""
    webhook_secret: str = ""
    ai_auto_reply: bool = False
    ai_require_approval: bool = True
    agent_id: str = "website_assistant"


class ChannelAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    platform: str
    name: str
    external_account_id: str
    is_active: bool
    ai_auto_reply: bool
    ai_require_approval: bool
    agent_id: str
    token_type: str = ""
    token_is_valid: bool | None = None
    token_expires_at: datetime | None = None
    token_checked_at: datetime | None = None
    token_error: str = ""
    token_health: str = Field(default="missing")
    created_at: datetime


class ChannelAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=140)
    external_account_id: str | None = Field(default=None, min_length=1, max_length=160)
    access_token: str | None = None
    verify_token: str | None = None
    webhook_secret: str | None = None
    is_active: bool | None = None
    ai_auto_reply: bool | None = None
    ai_require_approval: bool | None = None


class ChannelAccountStatsRead(BaseModel):
    total_messages: int
    incoming_messages: int
    outgoing_messages: int
    comment_messages: int
    total_contacts: int
    pending_approvals: int
    active_autorules: int
    autodm_sent: int


class ChannelAccountDetailRead(BaseModel):
    account: ChannelAccountRead
    stats: ChannelAccountStatsRead


class TokenVerifyResponse(BaseModel):
    level: Literal["ok", "warn", "error"]
    message: str
    account: ChannelAccountRead


class ChannelAccountDeleteResponse(BaseModel):
    outcome: Literal["deleted", "deactivated"]
    account_id: int


class ChannelContactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    account_id: int
    external_user_id: str
    name: str
    username: str
    phone: str
    is_blocked: bool


class ChannelMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    account_id: int
    contact_id: int
    external_message_id: str
    direction: str
    message_type: str
    text: str
    status: str
    created_at: datetime


class ChannelSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: int
    contact_id: int
    text: str = Field(min_length=1)


class PendingAIReplyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    account_id: int
    contact_id: int
    inbound_message_id: int
    suggested_text: str
    status: str
    error_message: str
    created_at: datetime


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    edited_text: str | None = None


class AutoReplyRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: int
    name: str = Field(min_length=1, max_length=120)
    media_id: str = ""
    keywords: list[str] = Field(default_factory=list)
    reply_text: str = Field(min_length=1)
    public_reply: str = Field(default="", max_length=300)
    is_active: bool = True


class AutoReplyRuleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    account_id: int
    name: str
    media_id: str
    keywords_json: list[str]
    reply_text: str
    public_reply: str = ""
    is_active: bool


class InstagramAccountSnapshotRead(BaseModel):
    profile: InstagramProfileData | None = None
    profile_error: str = ""
    media: list[InstagramMediaItem] = Field(default_factory=list)
    media_error: str = ""
    next_cursor: str = ""
    prev_cursor: str = ""
    rules: list[AutoReplyRuleRead] = Field(default_factory=list)
