from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone

from core.safety import safe_url


class GlobalNotification(models.Model):
    """Platform-wide in-app notification usable by any Django app (CRM, Meta, AI, CMS, etc.)."""

    class Level(models.TextChoices):
        INFO = "info", "Info"
        SUCCESS = "success", "Success"
        WARNING = "warning", "Warning"
        ERROR = "error", "Error"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="global_notifications",
    )
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    url = models.CharField(max_length=500, blank=True)
    category = models.CharField(max_length=40, default="system", db_index=True)
    level = models.CharField(max_length=16, choices=Level.choices, default=Level.INFO)
    metadata = models.JSONField(default=dict, blank=True)
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["user", "is_read", "-created_at"], name="core_notif_inbox"),
        ]

    def __str__(self) -> str:
        return f"[{self.category}] {self.title}"


class FollowUpChannel(models.Model):
    """Customizable follow-up channel (e.g. WhatsApp, Call, Email, Payment, Task, or user-created)."""

    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=60, unique=True)
    icon = models.CharField(max_length=60, default="fa-solid fa-bolt")
    color = models.CharField(max_length=20, default="indigo")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_followup_channels",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name


class FollowUp(models.Model):
    """Unified follow-up usable for any CRM customer, opportunity, meeting, payment, or general task."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    class Kind(models.TextChoices):
        TODO = "todo", "To-do"
        FOLLOW_UP = "follow_up", "Follow-up"
        CALL = "call", "Call"
        MEETING = "meeting", "Meeting prep"
        PAYMENT = "payment", "Payment"

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        AI = "ai", "AI"
        TRIGGER = "trigger", "Automation"

    class Recurrence(models.TextChoices):
        NONE = "", "Does not repeat"
        DAILY = "daily", "Every day"
        WEEKDAYS = "weekdays", "Every weekday"
        WEEKLY = "weekly", "Every week"
        MONTHLY = "monthly", "Every month"

    title = models.CharField(max_length=200)
    note = models.TextField(blank=True, max_length=2000)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.FOLLOW_UP, db_index=True)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    remind_before_minutes = models.PositiveSmallIntegerField(default=0, help_text="Notify this many minutes before due")
    recurrence = models.CharField(max_length=16, choices=Recurrence.choices, blank=True, default="")
    channel = models.ForeignKey(
        FollowUpChannel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="follow_ups",
    )
    due_at = models.DateTimeField(db_index=True)
    priority = models.CharField(max_length=12, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="follow_ups",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_follow_ups",
    )
    related_label = models.CharField(max_length=150, blank=True)
    related_url = models.CharField(max_length=500, blank=True)
    customer = models.ForeignKey(
        "crm.Customer",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="follow_ups",
    )
    opportunity = models.ForeignKey(
        "crm.Opportunity",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="follow_ups",
    )
    entity_type = models.CharField(max_length=40, blank=True, db_index=True)
    entity_id = models.CharField(max_length=64, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("due_at",)
        indexes = [
            models.Index(fields=["status", "due_at"], name="core_followup_status_due"),
            models.Index(fields=["assigned_to", "status", "due_at"], name="core_followup_assignee"),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({timezone.localtime(self.due_at):%d %b %I:%M %p})"

    @property
    def channel_name(self) -> str:
        return self.channel.name if self.channel else "General"

    def get_channel_display(self) -> str:
        return self.channel_name

    @property
    def safe_related_url(self) -> str:
        return safe_url(self.related_url)

    @property
    def is_overdue(self) -> bool:
        return self.status == self.Status.PENDING and self.due_at < timezone.now()


class JobRunLog(models.Model):
    """Execution log for background jobs (Dramatiq actors) and periodic schedulers across apps."""

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"

    job_name = models.CharField(max_length=120, db_index=True)
    queue = models.CharField(max_length=80, default="default", db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING, db_index=True)
    message_id = models.CharField(max_length=100, blank=True, db_index=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    retries = models.PositiveSmallIntegerField(default=0)
    detail = models.TextField(blank=True)
    params = models.JSONField(default=dict, blank=True, help_text='What the job was called with: {"args": [...], "kwargs": {...}}')
    result = models.TextField(blank=True, help_text="What the job returned (a short summary)")
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-started_at",)
        indexes = [
            models.Index(fields=["status", "-started_at"], name="core_job_status_idx"),
            models.Index(fields=["queue", "-started_at"], name="core_job_queue_idx"),
        ]

    def __str__(self) -> str:
        return f"[{self.queue}] {self.job_name} ({self.status})"


class AuditLog(models.Model):
    """Platform-wide audit trail for security, settings, and record changes across all apps."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    app = models.CharField(max_length=40, default="core", db_index=True)
    action = models.CharField(max_length=60, db_index=True)
    target_label = models.CharField(max_length=200)
    target_url = models.CharField(max_length=500, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["app", "-created_at"], name="core_audit_app_idx"),
        ]

    def __str__(self) -> str:
        return f"[{self.app}] {self.action}: {self.target_label}"

    @property
    def safe_target_url(self) -> str:
        return safe_url(self.target_url)


class BriefCategory(models.Model):
    """Customizable workspace brief/report category (defaults + user-created anytime)."""

    COLOR_CHOICES = [
        ("indigo", "Indigo"),
        ("emerald", "Emerald"),
        ("amber", "Amber"),
        ("rose", "Rose"),
        ("blue", "Blue"),
        ("violet", "Violet"),
        ("slate", "Slate"),
    ]

    COLOR_CSS = {
        "indigo": "bg-indigo-500/12 text-indigo-600 dark:text-indigo-400 border-indigo-500/25",
        "emerald": "bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-emerald-500/25",
        "amber": "bg-amber-500/12 text-amber-600 dark:text-amber-400 border-amber-500/25",
        "rose": "bg-rose-500/12 text-rose-600 dark:text-rose-400 border-rose-500/25",
        "blue": "bg-blue-500/12 text-blue-600 dark:text-blue-400 border-blue-500/25",
        "violet": "bg-violet-500/12 text-violet-600 dark:text-violet-400 border-violet-500/25",
        "slate": "bg-subtle text-muted border-line",
    }

    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=70, unique=True)
    icon = models.CharField(max_length=50, default="fa-solid fa-file-lines")
    color = models.CharField(max_length=20, choices=COLOR_CHOICES, default="indigo")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="brief_categories",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)
        verbose_name_plural = "Brief categories"

    def __str__(self) -> str:
        return self.name

    @property
    def badge_css(self) -> str:
        return self.COLOR_CSS.get(self.color, self.COLOR_CSS["slate"])


class Brief(models.Model):
    """Unified workspace briefs, meeting prep notes, onboarding plans, and AI/manual analyses."""

    class Source(models.TextChoices):
        MANUAL = "manual", "Manual / UI"
        AUTO = "auto", "Auto-Generated"
        SCHEDULED = "scheduled", "Scheduled Cron / Trigger"
        AI_TOOL = "ai_tool", "AI Assistant"
        EVENT = "event", "Event Trigger"

    class Status(models.TextChoices):
        NEW = "new", "New"
        REVIEWED = "reviewed", "Reviewed"
        ACTIONED = "actioned", "Actioned"
        ARCHIVED = "archived", "Archived"

    title = models.CharField(max_length=200)
    category = models.ForeignKey(
        BriefCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="briefs",
    )
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL, db_index=True)
    app_scope = models.CharField(max_length=40, default="core", db_index=True)

    agent_id = models.CharField(max_length=64, blank=True, db_index=True)
    trigger_name = models.CharField(max_length=120, blank=True)
    thread_id = models.CharField(max_length=64, blank=True)
    run_id = models.CharField(max_length=64, blank=True, db_index=True)

    target_content_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True)
    target_object_id = models.CharField(max_length=64, blank=True, db_index=True)
    target_object = GenericForeignKey("target_content_type", "target_object_id")
    target_label = models.CharField(max_length=200, blank=True)
    target_url = models.CharField(max_length=500, blank=True)

    summary = models.TextField(blank=True)
    key_points = models.JSONField(default=list, blank=True)
    next_plan = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True)
    metrics = models.JSONField(default=dict, blank=True)

    brief_date = models.DateField(default=timezone.localdate, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW, db_index=True)
    is_pinned = models.BooleanField(default=False)
    for_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="workspace_briefs",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_briefs",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-is_pinned", "-brief_date", "-created_at")
        indexes = [
            models.Index(fields=["app_scope", "-created_at"], name="core_brief_app_idx"),
            models.Index(fields=["brief_date", "-created_at"], name="core_brief_date_idx"),
            models.Index(fields=["target_content_type", "target_object_id"], name="core_brief_target_idx"),
        ]

    def __str__(self) -> str:
        cat = self.category.name if self.category_id else "General"
        return f"[{cat}] {self.title}"

    @property
    def category_name(self) -> str:
        return self.category.name if self.category_id else "General"

    @property
    def safe_target_url(self) -> str:
        return safe_url(self.target_url)

    @property
    def pending_steps_count(self) -> int:
        return sum(1 for item in (self.next_plan or []) if isinstance(item, dict) and not item.get("done"))
