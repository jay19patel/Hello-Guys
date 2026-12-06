from django.contrib import admin

from creative_studio.models import CreativeAsset


@admin.register(CreativeAsset)
class CreativeAssetAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "format", "status", "created_by", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("title", "brief")
