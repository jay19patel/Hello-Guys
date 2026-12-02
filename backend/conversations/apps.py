from django.apps import AppConfig


class ConversationsConfig(AppConfig):
    """Customer conversations: the Website Chat pages, the "open this chat" link and chat alerts for every channel.

    Data stays where it lives: hello_guy_ai.Thread (the conversation and who answers it), meta_connector
    (WhatsApp/Instagram messages; their chat pages are in Meta → Chats), crm (customers and leads).
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "conversations"
    verbose_name = "Conversations"

    def ready(self) -> None:
        from conversations import signals  # noqa: F401  "Chat waiting" / "New message" alerts
