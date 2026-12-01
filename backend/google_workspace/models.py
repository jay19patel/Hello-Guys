"""Google Workspace models: OAuth credentials/account and synced Google Drive files."""

from django.conf import settings
from django.db import models

from core.crypto import decrypt, encrypt


class GoogleAccount(models.Model):
    """Workspace-wide Google OAuth app credentials and connected account refresh token.

    Secrets are Fernet-encrypted with FIELD_ENCRYPTION_KEY. Edited in Google Workspace > Auth, never shown back.
    """

    client_id = models.CharField(max_length=255, blank=True)
    client_secret_encrypted = models.TextField(blank=True)
    refresh_token_encrypted = models.TextField(blank=True)
    email = models.EmailField(blank=True, help_text="The connected Google account")
    scopes = models.TextField(blank=True)
    calendar_id = models.CharField(max_length=255, default="primary")
    root_folder_id = models.CharField(max_length=128, blank=True, help_text="Drive folder holding customer folders")
    connected_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Google account"

    def __str__(self) -> str:
        return self.email or "Google (not connected)"

    @classmethod
    def get_solo(cls) -> "GoogleAccount":
        return cls.objects.order_by("pk").first() or cls.objects.get_or_create(pk=1)[0]

    @property
    def client_secret(self) -> str:
        return decrypt(self.client_secret_encrypted)

    @client_secret.setter
    def client_secret(self, raw: str) -> None:
        self.client_secret_encrypted = encrypt(raw or "")

    @property
    def refresh_token(self) -> str:
        return decrypt(self.refresh_token_encrypted)

    @refresh_token.setter
    def refresh_token(self, raw: str) -> None:
        self.refresh_token_encrypted = encrypt(raw or "")

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret_encrypted)

    @property
    def is_connected(self) -> bool:
        return bool(self.refresh_token_encrypted)


class GoogleFile(models.Model):
    """A Google Drive item created or uploaded for a customer (folder, Doc, Sheet, or uploaded file)."""

    class Kind(models.TextChoices):
        FOLDER = "folder", "Folder"
        DOCUMENT = "document", "Google Doc"
        SPREADSHEET = "spreadsheet", "Google Sheet"
        FILE = "file", "File"

    customer = models.ForeignKey("crm.Customer", on_delete=models.CASCADE, related_name="google_files")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    google_id = models.CharField(max_length=128, unique=True)
    name = models.CharField(max_length=255)
    url = models.URLField(max_length=500)
    shared_with = models.JSONField(default=list, blank=True, help_text="[{email, role}] shared from the workspace")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return self.name
