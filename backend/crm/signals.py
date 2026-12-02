"""Automatic CRM brief generation hooks. (Chat alerts: conversations/signals.py.)"""

import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from crm.models import Customer, Meeting

logger = logging.getLogger(__name__)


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
