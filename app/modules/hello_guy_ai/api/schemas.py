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
    voice: str = ""
    accent: str = ""
    in_meeting: bool = True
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
    voice: str = ""
    accent: str = ""
    in_meeting: bool = True
    is_active: bool = True


class LLMModelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: Literal["chat", "embedding", "image"] = "chat"
    model_id: str = Field(min_length=1, max_length=160)
    api_base: str = ""
    api_key: str = ""
    is_default: bool = True
    is_active: bool = True
    params: dict[str, Any] = Field(default_factory=dict)


class LLMModelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: Literal["chat", "embedding", "image"] | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=160)
    api_base: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    is_default: bool | None = None
    is_active: bool | None = None
    params: dict[str, Any] | None = None


class LLMModelTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    saved_model_id: int | None = None
    name: str = ""
    model_id: str = Field(default="", max_length=160)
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

    ai_enabled: bool | None = None
    default_system_prompt: str | None = None
    daily_token_limit_per_user: int | None = Field(default=None, ge=100)
    tts_voice_en: str | None = None
    tts_voice_hi: str | None = None
    tts_voice_gu: str | None = None
    stt_base_url: str | None = None
    stt_model: str | None = None
    stt_api_key: str | None = None
    clear_stt_api_key: bool = False
    livekit_url: str | None = None
    livekit_public_url: str | None = None
    livekit_api_key: str | None = None
    livekit_api_secret: str | None = None
    clear_livekit_api_secret: bool = False
    research_topics: str | None = None
    youtube_api_key: str | None = None
    clear_youtube_api_key: bool = False


class AIConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ai_enabled: bool = False
    default_system_prompt: str
    daily_token_limit_per_user: int
    retention_days: int
    default_timezone: str
    tts_voice_en: str = ""
    tts_voice_hi: str = ""
    tts_voice_gu: str = ""
    stt_base_url: str = ""
    stt_model: str = ""
    livekit_url: str = ""
    livekit_public_url: str = ""
    livekit_api_key: str = ""
    research_topics: str = ""


class TranscribeRead(BaseModel):
    text: str
    language: str = ""


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=4000)
    voice: str = ""


class MeetingAgentRead(BaseModel):
    id: str
    name: str
    description: str = ""
    role: str
    voice: str
    accent: str


class MeetingAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=8000)
    mode: str = "auto"
    agent_ids: list[str] = Field(default_factory=list)
    thread_map: dict[str, str] = Field(default_factory=dict)
    last_agent_id: str = ""
    timezone: str = "Asia/Kolkata"


class MeetingDispatchRead(BaseModel):
    agent_id: str
    agent_name: str
    role: str
    voice: str
    accent: str
    thread_id: str
    run_id: str
    run_status: str
    reply: str = ""
    stream_url: str


class MeetingAskRead(BaseModel):
    reason: str
    dispatches: list[MeetingDispatchRead]


class LocalDiscoveredLLM(BaseModel):
    label: str
    profile_name: str
    provider: str
    kind: Literal["chat", "embedding", "image"] = "chat"
    model_id: str
    api_base: str
    detail: str = ""


class LocalDiscoveredSTT(BaseModel):
    label: str
    engine: str
    base_url: str
    model: str
    api_key: str
    running: bool


class LocalDiscoveredLiveKit(BaseModel):
    label: str
    livekit_url: str
    livekit_public_url: str
    api_key: str
    api_secret: str
    running: bool


class LocalDiscoveryRead(BaseModel):
    in_docker: bool
    ollama_running: bool
    ollama_url: str = ""
    lm_studio_running: bool = False
    lm_studio_url: str = ""
    llm_models: list[LocalDiscoveredLLM] = Field(default_factory=list)
    stt_options: list[LocalDiscoveredSTT] = Field(default_factory=list)
    webrtc_options: list[LocalDiscoveredLiveKit] = Field(default_factory=list)
    chatterbox_running: bool = False
    chatterbox_url: str = ""


class LiveKitTokenRead(BaseModel):
    url: str
    token: str
    room: str
