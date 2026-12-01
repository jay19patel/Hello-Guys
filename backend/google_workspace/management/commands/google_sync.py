"""Pull changes made in Google into the workspace: meetings and Drive files.

python manage.py google_sync          # loop forever, every 5 minutes
python manage.py google_sync --once   # single pass (cron / tests)
"""

import logging
import time

from django.core.management.base import BaseCommand

from google_workspace import services as google
from google_workspace.models import GoogleAccount

logger = logging.getLogger(__name__)

EVERY_SECONDS = 300


class Command(BaseCommand):
    help = "Pull Google Calendar and Drive changes into the workspace"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run one pass and exit")

    def handle(self, *args, once: bool = False, **options):
        from core.jobs import record_job_run, touch_heartbeat

        while True:
            try:
                touch_heartbeat("google_sync", ttl_seconds=600)
                if GoogleAccount.get_solo().is_connected:
                    cal = google.import_calendar_events()
                    files = google.pull_files()
                    if cal["created"] or cal["updated"] or files:
                        summary = f"{cal['created']} imported, {cal['updated']} updated meeting(s), {files} Drive item(s) updated"
                        record_job_run("google_sync", "google_sync", lambda: summary, detail=summary)
                        logger.info("From Google: %s", summary)
            except Exception:
                logger.exception("Google pull failed")
            if once:
                return
            time.sleep(EVERY_SECONDS)
