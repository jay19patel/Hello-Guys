"""Domain exceptions for hello_guy_ai."""

from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)


class ThreadNotFoundError(NotFoundError):
    default_code = "ai.thread_not_found"


class RunNotFoundError(NotFoundError):
    default_code = "ai.run_not_found"


class AgentNotFoundError(NotFoundError):
    default_code = "ai.agent_not_found"


class ThreadBusyError(ConflictError):
    """Thread already has an active queued/running/paused run."""

    default_code = "ai.thread_busy"


class DailyTokenQuotaError(ValidationError):
    """User exceeded configured daily LLM token budget."""

    default_code = "ai.daily_quota_exceeded"


class SafeExpressionError(ValidationError):
    """Trigger condition AST expression is invalid or uses disallowed syntax."""

    default_code = "ai.unsafe_expression"


class LLMConfigurationError(ValidationError):
    """No active chat LLM model / API key is configured."""

    default_code = "ai.llm_not_configured"


class VoiceProcessingError(ValidationError):
    """Speech-to-text, text-to-speech, or LiveKit configuration/processing failed."""

    default_code = "ai.voice_processing_error"


class AIDisabledError(ServiceUnavailableError):
    """AI features are switched off (Manual Mode is active)."""

    default_code = "ai.disabled"
