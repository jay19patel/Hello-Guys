"""Scheduler: due reminders, scheduled triggers, stale-run cleanup, daily knowledge reconcile.

Run ONE long-lived process (or several: a Redis lock elects a leader; reminders are exactly-once anyway).

python manage.py hello_guy_scheduler          # loop forever
python manage.py hello_guy_scheduler --once   # single tick (cron / tests)
"""

import logging
import time
import uuid

from django.core.management.base import BaseCommand
from django.utils import timezone

from hello_guy_ai.core.events import get_redis
from hello_guy_ai.services.chat import fail_stale_runs
from hello_guy_ai.services.triggers import due_scheduled_triggers

logger = logging.getLogger(__name__)

LOCK_KEY = "hello_guy_ai:scheduler:leader"
RECONCILE_KEY = "hello_guy_ai:scheduler:knowledge-reconcile"
LOCK_TTL = 90
TICK_SECONDS = 15  # a reminder fires at most this late
PREP_LEAD_MINUTES = 60  # pre-meeting report this long before each meeting
# Renew only if we still own the lock (atomic compare-and-expire).
RENEW = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"


class Command(BaseCommand):
    help = "Fire due reminders and scheduled triggers, clean up stale runs, reconcile knowledge daily"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run one tick and exit")

    def handle(self, *args, once: bool = False, **options):
        from hello_guy_ai.tasks.actors import fire_trigger, reconcile_knowledge

        redis = get_redis()
        me = uuid.uuid4().hex
        while True:
            leader = redis.set(LOCK_KEY, me, nx=True, ex=LOCK_TTL) or redis.eval(RENEW, 1, LOCK_KEY, me, LOCK_TTL)
            if leader:
                try:
                    self.tick(redis, fire_trigger, reconcile_knowledge)
                except Exception:  # DB/broker blip: log and try again next tick, never exit
                    logger.exception("Scheduler tick failed")
            if once:
                return
            time.sleep(TICK_SECONDS)

    def tick(self, redis, fire_trigger, reconcile_knowledge) -> None:
        from core.jobs import fail_stale_job_logs, prune_old_job_logs, record_job_run, touch_heartbeat

        touch_heartbeat("hello_guy_scheduler", ttl_seconds=120)
        for trigger_id in due_scheduled_triggers():
            fire_trigger.send(trigger_id)
            logger.info("Scheduled trigger %s fired", trigger_id)
        try:
            from core.follow_ups import notify_due_follow_ups  # host app: team follow-ups that reached their due time

            notified = notify_due_follow_ups()
            if notified:
                record_job_run("due_followups", "scheduler", lambda: notified, detail=f"{notified} follow-up(s) alerted")
        except Exception:  # must never stop reminders/triggers from firing
            logger.exception("Could not notify due follow-ups")
        fail_stale_runs()
        local_now = timezone.localtime()
        # Creative Studio: research content ideas once every morning (runs on the worker; review them in the Studio).
        if local_now.hour >= 7 and redis.set(f"creative_studio:research:{local_now.date().isoformat()}", "1", nx=True, ex=36 * 3600):
            try:
                from creative_studio.tasks import research_task

                research_task.send("daily")
            except Exception:
                logger.exception("Could not queue the daily content research")
        # Before the 9 AM brief, so briefs and meeting prep see today's delays and silent customers.
        if local_now.hour >= 8 and redis.set(f"crm:facts:daily:{local_now.date().isoformat()}", "1", nx=True, ex=36 * 3600):
            try:
                from core.jobs import run_customer_memory

                record_job_run("customer_memory", "scheduler", run_customer_memory)
            except Exception:
                logger.exception("Could not refresh customer memory")
        if local_now.hour >= 9:
            brief_key = f"core:briefs:daily:{local_now.date().isoformat()}"
            if redis.set(brief_key, "1", nx=True, ex=36 * 3600):
                try:
                    from core.briefs import create_daily_workspace_brief

                    record_job_run("daily_brief", "scheduler", lambda: create_daily_workspace_brief(notify_users=True))
                    self.project_briefs()
                except Exception:
                    logger.exception("Could not generate daily workspace brief")
        if local_now.hour >= 19 and redis.set(f"core:briefs:eod:{local_now.date().isoformat()}", "1", nx=True, ex=36 * 3600):
            try:
                from core.briefs import create_daily_workspace_brief

                record_job_run("daily_brief", "scheduler", lambda: create_daily_workspace_brief(category_name="EOD Recap", notify_users=True))
            except Exception:
                logger.exception("Could not generate EOD recap")
        self.meeting_prep(redis)
        if redis.set("core:jobs:prune-daily", "1", nx=True, ex=24 * 3600):
            from core.briefs import prune_old_briefs

            fail_stale_job_logs()
            prune_old_job_logs(days=14)
            prune_old_briefs(days=90)
        if redis.set(RECONCILE_KEY, "1", nx=True, ex=24 * 3600):  # first tick after deploy, then daily
            reconcile_knowledge.send()

    def meeting_prep(self, redis) -> None:
        """Rebuild each meeting's prep brief ~1 hour before it starts: the one made at booking time is stale by then."""
        from datetime import timedelta

        from core.briefs import create_meeting_prep
        from core.models import Brief
        from crm.models import Meeting

        now = timezone.now()
        soon = Meeting.objects.filter(status=Meeting.Status.SCHEDULED, start_at__gt=now, start_at__lte=now + timedelta(minutes=PREP_LEAD_MINUTES))
        for mtg in soon.select_related("customer", "opportunity", "organizer"):
            if redis.set(f"core:briefs:meeting-prep:{mtg.pk}:{mtg.start_at.isoformat()}", "1", nx=True, ex=24 * 3600):
                try:
                    create_meeting_prep(mtg, user=mtg.organizer, source=Brief.Source.SCHEDULED, notify_users=True)
                except Exception:
                    logger.exception("Could not build prep brief for meeting #%s", mtg.pk)

    def project_briefs(self) -> None:
        from core.briefs import create_project_brief
        from core.models import Brief
        from pms.models import Project

        for project in Project.objects.filter(status=Project.Status.ACTIVE):
            try:
                create_project_brief(project, source=Brief.Source.SCHEDULED)
            except Exception:
                logger.exception("Could not build daily brief for project #%s", project.pk)
