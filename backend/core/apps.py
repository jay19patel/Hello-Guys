from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'
    verbose_name = 'Core Portal & System Engine'

    def ready(self):
        from django.db.models.signals import post_migrate

        from core.roles import sync_role_permissions

        # every app: each one creates its own permissions in its post_migrate, after core's
        post_migrate.connect(sync_role_permissions, dispatch_uid="core_sync_role_permissions")
