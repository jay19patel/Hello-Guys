"""Chat alerts for every channel (website, WhatsApp, Instagram): one unread bell item per chat, not per message."""

from django.dispatch import receiver
from django.urls import reverse

from core import notifications
from core.roles import notify_team
from hello_guy_ai.services.chat import human_requested, live_message_received


@receiver(human_requested, dispatch_uid="conversations_human_requested")
def chat_needs_a_person(sender, thread, reason="", **kwargs):
    notify_team(f"Chat waiting: {thread.name or 'website visitor'}", reason or "Asked to talk to the team",
                reverse("conversations:open", args=[thread.pk]), once_per_url=True, category="chat")


@receiver(live_message_received, dispatch_uid="conversations_live_message")
def visitor_replied(sender, thread, message, **kwargs):
    url = reverse("conversations:open", args=[thread.pk])
    title = f"New message from {thread.name or 'visitor'}"
    if thread.handled_by_id:
        notifications.notify_many([thread.handled_by], title=title, body=message.content[:300], url=url,
                                  category="chat", once_per_url=True)
    else:
        notify_team(title, message.content[:300], url, once_per_url=True, category="chat")
