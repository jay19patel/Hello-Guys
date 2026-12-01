from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("crm", "0010_move_google_models_to_google_workspace"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="GoogleAccount",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("client_id", models.CharField(blank=True, max_length=255)),
                        ("client_secret_encrypted", models.TextField(blank=True)),
                        ("refresh_token_encrypted", models.TextField(blank=True)),
                        ("email", models.EmailField(blank=True, help_text="The connected Google account", max_length=254)),
                        ("scopes", models.TextField(blank=True)),
                        ("calendar_id", models.CharField(default="primary", max_length=255)),
                        ("root_folder_id", models.CharField(blank=True, help_text="Drive folder holding customer folders", max_length=128)),
                        ("connected_at", models.DateTimeField(blank=True, null=True)),
                        ("last_error", models.TextField(blank=True)),
                        ("updated_at", models.DateTimeField(auto_now=True)),
                    ],
                    options={
                        "verbose_name": "Google account",
                    },
                ),
                migrations.CreateModel(
                    name="GoogleFile",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        (
                            "kind",
                            models.CharField(
                                choices=[
                                    ("folder", "Folder"),
                                    ("document", "Google Doc"),
                                    ("spreadsheet", "Google Sheet"),
                                    ("file", "File"),
                                ],
                                max_length=20,
                            ),
                        ),
                        ("google_id", models.CharField(max_length=128, unique=True)),
                        ("name", models.CharField(max_length=255)),
                        ("url", models.URLField(max_length=500)),
                        ("shared_with", models.JSONField(blank=True, default=list, help_text="[{email, role}] shared from the workspace")),
                        ("created_at", models.DateTimeField(auto_now_add=True)),
                        (
                            "created_by",
                            models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL),
                        ),
                        (
                            "customer",
                            models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="google_files", to="crm.customer"),
                        ),
                    ],
                    options={
                        "ordering": ("-created_at",),
                    },
                ),
            ],
            database_operations=[],
        ),
    ]
