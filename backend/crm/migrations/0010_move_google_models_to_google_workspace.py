from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("crm", "0009_emailmessage_sentiment"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(name="GoogleFile"),
                migrations.DeleteModel(name="GoogleAccount"),
            ],
            database_operations=[
                migrations.AlterModelTable(
                    name="GoogleAccount",
                    table="google_workspace_googleaccount",
                ),
                migrations.AlterModelTable(
                    name="GoogleFile",
                    table="google_workspace_googlefile",
                ),
            ],
        ),
    ]
