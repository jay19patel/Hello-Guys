"""Pydantic v2 schemas for workspace_ops."""

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

# SQLite hands back naive UTC; tag it so JSON carries an offset and browsers don't read it as local.
UtcDatetime = Annotated[
    datetime, AfterValidator(lambda v: v.replace(tzinfo=UTC) if v.tzinfo is None else v)
]


class NotificationRead(BaseModel):
    """API view of GlobalNotification."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    title: str
    body: str
    url: str
    category: str
    level: str
    metadata_json: dict[str, Any]
    is_read: bool
    read_at: UtcDatetime | None
    created_at: UtcDatetime


class MarkReadRequest(BaseModel):
    """Mark all or selected notification IDs as read."""

    ids: list[int] | None = None


class UnreadCountRead(BaseModel):
    """Unread notification count."""

    unread_count: int


class FollowUpChannelCreate(BaseModel):
    """Create follow-up channel."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    icon: str = Field(default="check", max_length=40)
    color: str = Field(default="#6366f1", max_length=24)


class FollowUpChannelRead(BaseModel):
    """Follow-up channel DTO."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    icon: str
    color: str
    is_active: bool


class FollowUpCreate(BaseModel):
    """Create a follow-up task or reminder."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=240)
    note: str = Field(default="", max_length=2000)
    kind: Literal["todo", "follow_up", "call", "meeting", "payment"] = "todo"
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    due_at: datetime | None = None
    recurrence: Literal["", "daily", "weekdays", "weekly", "monthly"] = ""
    remind_before_minutes: int = Field(default=15, ge=0, le=1440)
    channel_id: int | None = None
    assigned_to_id: int | None = None
    related_label: str = Field(default="", max_length=160)
    related_url: str = Field(default="", max_length=500)
    entity_type: str = Field(default="", max_length=64)
    entity_id: str = Field(default="", max_length=64)


class FollowUpUpdate(BaseModel):
    """Partial edit of a follow-up (only sent fields change)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=240)
    note: str | None = Field(default=None, max_length=2000)
    kind: Literal["todo", "follow_up", "call", "meeting", "payment"] | None = None
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    due_at: datetime | None = None
    recurrence: Literal["", "daily", "weekdays", "weekly", "monthly"] | None = None
    remind_before_minutes: int | None = Field(default=None, ge=0, le=1440)
    channel_id: int | None = None
    assigned_to_id: int | None = None
    related_label: str | None = Field(default=None, max_length=160)
    related_url: str | None = Field(default=None, max_length=500)


class QuickTodoRequest(BaseModel):
    """Free-form quick todo input (English/Hindi/Hinglish)."""

    text: str = Field(min_length=1, max_length=300)


class FollowUpActionRequest(BaseModel):
    """Status transition action on an existing follow-up."""

    action: Literal["done", "snooze", "cancel"]
    snooze_minutes: int = Field(default=60, ge=5, le=43200)
    due_at: datetime | None = None  # snooze to an exact time instead of +minutes


class FollowUpRead(BaseModel):
    """FollowUp API response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    note: str
    kind: str
    source: str
    priority: str
    status: str
    due_at: UtcDatetime | None
    recurrence: str
    remind_before_minutes: int
    channel_id: int | None
    assigned_to_id: int | None
    created_by_id: int | None
    related_label: str
    related_url: str
    entity_type: str
    entity_id: str
    completed_at: UtcDatetime | None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class BriefCreateRequest(BaseModel):
    """Generate or create an operational brief."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=240)
    target_type: str = ""
    target_id: str = ""
    app_scope: str = "workspace"
    summary: str = ""
    key_points: list[str] = Field(default_factory=list)


class BriefUpdateRequest(BaseModel):
    """Update brief review status, pin, or notes."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["new", "reviewed", "actioned", "archived"] | None = None
    is_pinned: bool | None = None
    notes: str | None = None


class BriefRead(BaseModel):
    """Brief API response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    source: str
    app_scope: str
    target_type: str
    target_id: str
    target_label: str
    target_url: str
    summary: str
    key_points_json: list[Any]
    next_plan_json: list[Any]
    metrics_json: dict[str, Any]
    notes: str
    brief_date: date | None
    status: str
    is_pinned: bool
    created_at: UtcDatetime


class AuditLogRead(BaseModel):
    """AuditLog API response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: int | None
    app: str
    action: str
    target_label: str
    target_url: str
    metadata_json: dict[str, Any]
    ip_address: str
    created_at: UtcDatetime


class JobRunLogRead(BaseModel):
    """JobRunLog API response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    job_name: str
    queue: str
    status: str
    duration_ms: int | None
    retries: int
    detail: str
    result: str
    error: str
    started_at: UtcDatetime
    finished_at: UtcDatetime | None


class JobStatsRead(BaseModel):
    """Background worker and JobRunLog summary metrics."""

    total: int
    running: int
    success: int
    failed: int
    failed_24h: int
    avg_duration_ms: int | None
    workers_online: int
    redis_ok: bool


class SchedulerTaskRead(BaseModel):
    """Registered periodic/cron or manual background task."""

    key: str
    name: str
    category: str
    schedule: str
    summary: str
    queue: str
    last_status: str | None = None
    last_run_at: UtcDatetime | None = None
    last_duration_ms: int | None = None


class TriggerJobRequest(BaseModel):
    """Trigger a background task execution."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    job_name: Literal["ping_worker", "sweep_due_followups", "sync_cms_knowledge"]


class FollowUpStatsRead(BaseModel):
    """Follow-up dashboard KPI metrics."""

    pending: int
    overdue: int
    due_today: int
    done: int
    cancelled: int
    total: int
    completion_rate: int | None = None


class SearchHitRead(BaseModel):
    """Cmd+K federated search hit."""

    module: str
    entity_type: str
    entity_id: str
    title: str
    subtitle: str
    url: str


class PortalOverviewRead(BaseModel):
    """Hub portal cross-module overview."""

    unread_notifications: int
    pending_followups: int
    modules: dict[str, dict[str, int]]
