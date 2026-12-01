from django.contrib import admin

from google_workspace.models import GoogleAccount, GoogleFile


@admin.register(GoogleFile)
class GoogleFileAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "customer", "created_at")
    list_filter = ("kind", "created_at")
    search_fields = ("name", "google_id", "customer__name")
    list_select_related = ("customer", "created_by")
    readonly_fields = ("google_id", "url", "shared_with", "created_by", "created_at")


@admin.register(GoogleAccount)
class GoogleAccountAdmin(admin.ModelAdmin):
    """Read-only here: connect, disconnect and change credentials in Google Workspace > Auth."""

    list_display = ("email", "connected_at", "calendar_id")
    exclude = ("client_secret_encrypted", "refresh_token_encrypted")
    readonly_fields = ("client_id", "email", "scopes", "calendar_id", "root_folder_id", "connected_at", "last_error")

    def has_add_permission(self, request):
        return False
