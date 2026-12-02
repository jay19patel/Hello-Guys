"""Live-chat alerts and automatic CRM brief generation hooks."""

import logging

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.urls import reverse

from crm.models import Customer, Meeting
from hello_guy_ai.services.chat import human_requested, live_message_received
from meta_connector.roles import notify_team

logger = logging.getLogger(__name__)


@receiver(human_requested, dispatch_uid="crm_human_requested")
def chat_needs_a_person(sender, thread, reason="", **kwargs):
    notify_team(f"Chat waiting: {thread.name or 'website visitor'}", reason or "Asked to talk to the team",
                reverse("crm:inbox-thread", args=[thread.pk]))


@receiver(live_message_received, dispatch_uid="crm_live_message")
def visitor_replied(sender, thread, message, **kwargs):
    from core import notifications

    url = reverse("crm:inbox-thread", args=[thread.pk])
    if thread.handled_by_id:
        notifications.notify(
            user=thread.handled_by,
            title=f"New message from {thread.name or 'visitor'}",
            body=message.content[:300],
            url=url,
            category="crm",
        )
    else:
        notify_team(f"New message from {thread.name or 'visitor'}", message.content[:300], url)


@receiver(post_save, sender=Meeting, dispatch_uid="crm_meeting_auto_brief")
def create_brief_on_meeting_schedule(sender, instance, created=False, raw=False, **kwargs):
    """Automatically generate a Meeting Prep brief whenever a new upcoming CRM meeting is scheduled."""
    if not created or raw:
        return
    from datetime import timedelta
    from django.utils import timezone

    if instance.end_at and instance.end_at < timezone.now() - timedelta(hours=2):
        return
    try:
        from core.briefs import create_meeting_prep
        from core.models import Brief

        create_meeting_prep(instance, user=instance.organizer, source=Brief.Source.AUTO, notify_users=False)
    except Exception:
        logger.exception("Could not auto-create Meeting Prep brief for meeting #%s", instance.pk)


@receiver(post_save, sender=Customer, dispatch_uid="crm_customer_auto_brief")
def create_brief_on_customer_create(sender, instance, created=False, raw=False, **kwargs):
    """Automatically generate a Customer Onboarding brief whenever a CRM customer is created."""
    if not created or raw:
        return
    try:
        from core.briefs import create_customer_brief
        from core.models import Brief

        create_customer_brief(instance, user=instance.owner, source=Brief.Source.AUTO, notify_users=False)
    except Exception:
        logger.exception("Could not auto-create Customer Onboarding brief for customer #%s", instance.pk)
