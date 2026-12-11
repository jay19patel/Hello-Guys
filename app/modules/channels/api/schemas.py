"""Pydantic v2 DTOs for channels."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
    created_at: datetime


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


class AutoReplyRuleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    account_id: int
    name: str
    media_id: str
    keywords_json: list[str]
    reply_text: str
    is_active: bool
