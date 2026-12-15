"""SQLAlchemy 2.0 ORM models for hello_guy_ai (SQLite compatible)."""

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.constants import DEFAULT_TIMEZONE
from app.shared.mixins import SingletonMixin, TimestampMixin, utc_now


class AIConfig(SingletonMixin, TimestampMixin, Base):
    """Singleton global AI configuration (LLM limits, TTS/STT, LiveKit, and Research)."""

    __tablename__ = "ai_configs"

    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    default_system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    daily_token_limit_per_user: Mapped[int] = mapped_column(
        Integer, default=200_000, nullable=False
    )
    retention_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    default_timezone: Mapped[str] = mapped_column(
        String(64), default=DEFAULT_TIMEZONE, nullable=False
    )
    tts_voice_en: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tts_voice_hi: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tts_voice_gu: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    stt_base_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    stt_model: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    stt_api_key_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    livekit_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    livekit_public_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    livekit_api_key: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    livekit_api_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    research_topics: Mapped[str] = mapped_column(Text, default="", nullable=False)
    youtube_api_key_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)


class LLMModel(TimestampMixin, Base):
    """Configured LLM provider/model endpoint with Fernet-encrypted API key."""

    __tablename__ = "ai_llm_models"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="chat", nullable=False)
    model_id: Mapped[str] = mapped_column(String(160), nullable=False)
    api_base: Mapped[str] = mapped_column(
        String(300), default="https://api.openai.com/v1", nullable=False
    )
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key_encrypted)


class AgentProfile(TimestampMixin, Base):
    """Customizable AI agent persona, meeting voice/accent, & tool whitelist."""

    __tablename__ = "ai_agent_profiles"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    role: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    allowed_tools_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    llm_model_id: Mapped[int | None] = mapped_column(
        ForeignKey("ai_llm_models.id", ondelete="SET NULL"), nullable=True
    )
    voice: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    accent: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    in_meeting: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Thread(TimestampMixin, Base):
    """Persistent conversation thread with an AI agent (supports human handoff)."""

    __tablename__ = "ai_threads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    agent_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="New conversation", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="chat", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default=DEFAULT_TIMEZONE, nullable=False)
    human_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    needs_human: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    handled_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class Run(TimestampMixin, Base):
    """Single agent execution loop over a Thread (enforces 1 active run per thread)."""

    __tablename__ = "ai_runs"
    __table_args__ = (
        Index(
            "uq_ai_run_active_per_thread",
            "thread_id",
            unique=True,
            sqlite_where=text("status IN ('queued', 'running', 'paused')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    thread_id: Mapped[str] = mapped_column(
        ForeignKey("ai_threads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="queued", nullable=False)
    questions_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    answers_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Message(Base):
    """Persistent message turn inside an AI Thread (user, assistant, tool)."""

    __tablename__ = "ai_messages"
    __table_args__ = (Index("ix_ai_msg_thread_id_id", "thread_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(
        ForeignKey("ai_threads.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str | None] = mapped_column(
        ForeignKey("ai_runs.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tool_calls_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    tool_call_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class KnowledgeBase(TimestampMixin, Base):
    """Named SQLite-backed knowledge base for agent RAG search."""

    __tablename__ = "ai_knowledge_bases"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Document(TimestampMixin, Base):
    """Chunked knowledge document stored directly in SQLite."""

    __tablename__ = "ai_documents"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    knowledge_base_id: Mapped[int] = mapped_column(
        ForeignKey("ai_knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    chunks_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class AgentMemory(TimestampMixin, Base):
    """Scoped durable memory facts remembered by agents."""

    __tablename__ = "ai_agent_memories"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    scope: Mapped[str] = mapped_column(String(20), default="agent", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[str] = mapped_column(String(240), default="", nullable=False)


class Trigger(TimestampMixin, Base):
    """Event- or cron-driven automation trigger using SafeExpressionEvaluator."""

    __tablename__ = "ai_triggers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(140), unique=True, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(80), nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    condition_expr: Mapped[str] = mapped_column(Text, default="", nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    cron_expr: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
