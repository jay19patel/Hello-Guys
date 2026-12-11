"""Pydantic v2 DTOs for hello_guy_ai."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: str
    name: str
    role: str
    description: str
    allowed_tools_json: list[str]
    llm_model_id: int | None
    is_active: bool


class AgentProfileUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(min_length=2, max_length=80)
    name: str = Field(min_length=1, max_length=140)
    role: str = ""
    description: str = ""
    system_prompt: str = ""
    allowed_tools: list[str] = Field(default_factory=list)
    llm_model_id: int | None = None
    is_active: bool = True


class LLMModelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: Literal["chat", "embedding"] = "chat"
    model_id: str = Field(min_length=1, max_length=160)
    api_base: str = ""
    api_key: str = ""
    is_default: bool = True
    is_active: bool = True
    params: dict[str, Any] = Field(default_factory=dict)


class LLMModelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str | None = Field(default=None, min_length=1, max_length=160)
    api_base: str | None = None
    api_key: str | None = None
    is_default: bool | None = None
    is_active: bool | None = None
    params: dict[str, Any] | None = None


class LLMModelTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = ""
    model_id: str = Field(min_length=1, max_length=160)
    api_base: str = ""
    api_key: str = ""
    params: dict[str, Any] = Field(default_factory=dict)


class LLMModelTestRead(BaseModel):
    ok: bool
    model_id: str
    provider: str
    latency_ms: int
    reply: str = ""
    error: str = ""


class LLMModelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: str
    model_id: str
    api_base: str
    params_json: dict[str, Any] = Field(default_factory=dict)
    has_api_key: bool = False
    is_default: bool
    is_active: bool
    created_at: datetime


class AgentModelAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    llm_model_id: int | None = None


class ThreadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str = "general_assistant"
    title: str = "New conversation"
    timezone: str = "Asia/Kolkata"


class ThreadRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    agent_id: str
    user_id: int | None
    title: str
    source: str
    timezone: str
    human_mode: bool
    needs_human: bool
    created_at: datetime


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=16_000)


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    thread_id: str
    run_id: str | None
    role: str
    content: str
    tool_calls_json: list[dict[str, Any]]
    tool_call_id: str
    name: str
    created_at: datetime


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    thread_id: str
    agent_id: str
    status: str
    questions_json: list[dict[str, Any]]
    prompt_tokens: int
    completion_tokens: int
    error_message: str
    created_at: datetime


class SendMessageResponse(BaseModel):
    run: RunRead
    reply: MessageRead | None


class RunResumeRequest(BaseModel):
    answers: dict[str, Any]


class KnowledgeBaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    description: str = ""


class KnowledgeBaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    description: str
    enabled: bool


class DocumentIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=500_000)


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    knowledge_base_id: int
    title: str
    content_hash: str
    created_at: datetime


class TriggerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=140)
    agent_id: str
    prompt_template: str = Field(min_length=1)
    event_type: str = ""
    condition_expr: str = ""
    cron_expr: str = ""
    enabled: bool = True


class TriggerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    agent_id: str
    event_type: str
    condition_expr: str
    cron_expr: str
    enabled: bool
    last_fired_at: datetime | None


class AIConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_system_prompt: str | None = None
    daily_token_limit_per_user: int | None = Field(default=None, ge=100)


class AIConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    default_system_prompt: str
    daily_token_limit_per_user: int
    retention_days: int
    default_timezone: str
