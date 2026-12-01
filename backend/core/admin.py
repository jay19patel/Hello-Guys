from django.contrib import admin

from core.models import AuditLog, Brief, BriefCategory, FollowUp, FollowUpChannel, GlobalNotification, JobRunLog


@admin.register(GlobalNotification)
class GlobalNotificationAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "category", "level", "is_read", "created_at")
    list_filter = ("category", "level", "is_read", "created_at")
    search_fields = ("title", "body", "user__username", "user__email")
    readonly_fields = ("read_at", "created_at")


@admin.register(FollowUpChannel)
class FollowUpChannelAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "icon", "color", "is_active")
    list_editable = ("is_active",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(FollowUp)
class FollowUpAdmin(admin.ModelAdmin):
    list_display = ("title", "channel", "customer", "opportunity", "priority", "status", "due_at", "assigned_to")
    list_filter = ("status", "priority", "channel", "due_at")
    search_fields = ("title", "note", "related_label", "customer__name")
    list_select_related = ("channel", "assigned_to", "created_by", "customer", "opportunity")


@admin.register(JobRunLog)
class JobRunLogAdmin(admin.ModelAdmin):
    list_display = ("job_name", "queue", "status", "duration_ms", "retries", "started_at", "finished_at")
    list_filter = ("status", "queue", "started_at")
    search_fields = ("job_name", "message_id", "detail", "error")
    readonly_fields = ("started_at", "finished_at")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("app", "action", "target_label", "actor", "ip_address", "created_at")
    list_filter = ("app", "action", "created_at")
    search_fields = ("target_label", "action", "actor__username")
    readonly_fields = ("created_at",)


@admin.register(BriefCategory)
class BriefCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "icon", "color", "is_active")
    list_filter = ("color", "is_active")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Brief)
class BriefAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "source", "app_scope", "brief_date", "status", "is_pinned")
    list_filter = ("category", "source", "app_scope", "status", "is_pinned", "brief_date")
    search_fields = ("title", "summary", "notes", "agent_id", "target_label")
    readonly_fields = ("created_at", "updated_at")
