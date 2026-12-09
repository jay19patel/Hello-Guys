"""Background jobs monitoring, Dramatiq middleware, scheduler status registry, and system health."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import dramatiq
from croniter import croniter
from django.conf import settings
from django.db import close_old_connections, connection
from django.db.models import Max
from django.utils import timezone

from core import audit
from core.models import FollowUp, JobRunLog

logger = logging.getLogger(__name__)

KNOWN_QUEUES = (
    ("hello_guy_ai_chat", "AI Chat Runs"),
    ("creative_studio", "Creative Studio"),
    ("hello_guy_ai_triggers", "AI Triggers"),
    ("hello_guy_ai_ingest", "Knowledge Ingestion"),
    ("meta_webhooks", "Meta Webhooks"),
)

HEARTBEAT_PREFIX = "core:heartbeat:"


def _redis_url() -> str:
    return (
        getattr(settings, "HELLO_GUY_AI", {}).get("REDIS_URL")
        or os.environ.get("REDIS_URL")
        or "redis://127.0.0.1:6379/0"
    )


@lru_cache(maxsize=4)
def _redis_pool(url: str):
    """Cached Redis connection pool per URL so callers never leak sockets/FDs."""
    import redis

    return redis.Redis.from_url(
        url,
        socket_connect_timeout=0.6,
        socket_timeout=0.6,
        health_check_interval=30,
        decode_responses=True,
    )


def _redis_client():
    """Return the pooled Redis client, or None if unreachable."""
    try:
        client = _redis_pool(_redis_url())
        client.ping()
        return client
    except Exception:
        return None


def touch_heartbeat(name: str, ttl_seconds: int = 120) -> None:
    """Record a lightweight timestamp in Redis for long-running loops (scheduler, google_sync)."""
    client = _redis_client()
    if client is None:
        return
    try:
        client.set(f"{HEARTBEAT_PREFIX}{name}", timezone.now().isoformat(), ex=ttl_seconds)
    except Exception:
        pass


def get_heartbeat(name: str, client=None) -> datetime | None:
    r = client or _redis_client()
    if r is None:
        return None
    try:
        raw = r.get(f"{HEARTBEAT_PREFIX}{name}")
        return datetime.fromisoformat(raw) if raw else None
    except Exception:
        return None


def record_job_run(job_name: str, queue: str, fn: Callable[[], Any], *, detail: str = "") -> Any:
    """Execute `fn()` and log a `JobRunLog` row with status, duration, and any exception."""
    t0 = time.monotonic()
    log = JobRunLog.objects.create(
        job_name=job_name[:120],
        queue=queue[:80],
        status=JobRunLog.Status.RUNNING,
        detail=detail[:500],
    )
    try:
        result = fn()
    except Exception as exc:
        JobRunLog.objects.filter(pk=log.pk).update(
            status=JobRunLog.Status.FAILED,
            duration_ms=max(0, int((time.monotonic() - t0) * 1000)),
            error=f"{type(exc).__name__}: {exc}"[:2000],
            finished_at=timezone.now(),
        )
        raise
    summary = detail
    if result is not None and not summary:
        summary = str(result)[:500]
    JobRunLog.objects.filter(pk=log.pk).update(
        status=JobRunLog.Status.SUCCESS,
        duration_ms=max(0, int((time.monotonic() - t0) * 1000)),
        detail=summary[:500],
        result="" if result is None else str(result)[:2000],
        finished_at=timezone.now(),
    )
    return result


def _json_safe(value: Any) -> Any:
    """Job arguments as JSON (anything exotic becomes its repr), so the jobs page can show them."""
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return json.loads(json.dumps(value, default=repr))


# Plain-language names for jobs: (label, icon, what it does).
JOB_INFO = {
    "render_task": ("Render content", "fa-solid fa-clapperboard", "Creative Studio renders a video, poster or PDF."),
    "write_script_task": ("Write script", "fa-solid fa-pen-nib", "The AI writes or reworks a Creative Studio script."),
    "research_task": ("Research content ideas", "fa-solid fa-magnifying-glass-chart", "Reads news and YouTube and suggests content ideas."),
    "reply_with_ai": ("AI reply to a chat", "fa-solid fa-robot", "The AI answers an incoming WhatsApp / Instagram / Telegram message."),
    "process_webhook": ("Process incoming message", "fa-solid fa-satellite-dish", "Saves a webhook from Meta or Telegram and routes it."),
    "run_assistant": ("AI assistant run", "fa-solid fa-comments", "An AI assistant answers in a chat or thread."),
    "resume_assistant": ("AI assistant resumed", "fa-solid fa-play", "An assistant continues after an approval."),
    "fire_trigger": ("Automation trigger", "fa-solid fa-bolt", "A scheduled or event trigger runs an AI agent."),
    "ingest_document": ("Index a document", "fa-solid fa-file-import", "Splits and embeds a knowledge-base document."),
    "delete_document_vectors": ("Remove document vectors", "fa-solid fa-eraser", "Removes a deleted document from search."),
    "sync_knowledge_record": ("Sync a record to knowledge", "fa-solid fa-rotate", "Re-indexes one CMS/CRM record for the AI."),
    "reconcile_knowledge": ("Knowledge base sync", "fa-solid fa-database", "Brings AI knowledge in line with CMS/CRM data."),
    "reindex_knowledge": ("Re-index knowledge", "fa-solid fa-database", "Rebuilds every knowledge vector."),
    "daily_brief": ("Daily brief", "fa-solid fa-sun", "Builds the daily workspace brief and plan."),
    "customer_memory": ("Customer talking points", "fa-solid fa-lightbulb", "Refreshes talking points and tells owners about late projects."),
    "due_followups": ("Follow-up reminders", "fa-regular fa-bell", "Sends reminders for to-dos that are due."),
    "google_sync": ("Google sync", "fa-brands fa-google", "Syncs Calendar and Drive."),
    "gmail_sync": ("Gmail sync", "fa-solid fa-envelope", "Pulls customer replies from Gmail."),
    "webhook_cleanup": ("Webhook log cleanup", "fa-solid fa-broom", "Deletes old webhook logs."),
}


def describe_job(job: JobRunLog) -> dict[str, Any]:
    """What a job run was about, for people: label, icon, description and the record it worked on (if any)."""
    label, icon, about = JOB_INFO.get(job.job_name, (job.job_name.replace("_", " ").capitalize(), "fa-solid fa-gear", ""))
    args = (job.params or {}).get("args") or []
    if not args and job.detail:  # runs logged before params were stored: the first argument is in detail
        args = [job.detail.split(",")[0].strip().strip("'\"")]
    first = str(args[0]) if args else ""
    target_label, target_url = "", ""
    try:
        if job.job_name in ("render_task", "write_script_task") and first.isdigit():
            from creative_studio.models import CreativeAsset

            asset = CreativeAsset.objects.filter(pk=int(first)).only("title", "kind").first()
            target_label = f"{asset.title} ({asset.get_kind_display()})" if asset else f"Creative asset #{first} (deleted)"
            target_url = f"/creative-studio/{first}/" if asset else ""
        elif job.job_name == "research_task":
            target_label, target_url = ("Find ideas button" if first == "manual" else "Daily research"), "/creative-studio/ideas/"
        elif job.job_name in ("run_assistant", "resume_assistant") and first:
            from hello_guy_ai.models import Run

            run = Run.objects.filter(pk=first).select_related("thread").first()
            if run:
                target_label, target_url = run.thread.name or f"Thread {run.thread_id}", f"/ai/threads/{run.thread_id}/"
        elif job.job_name == "fire_trigger" and first.isdigit():
            from hello_guy_ai.models import Trigger

            trig = Trigger.objects.filter(pk=int(first)).first()
            target_label, target_url = (trig.name, f"/ai/triggers/?edit={trig.pk}") if trig else (f"Trigger #{first} (deleted)", "")
        elif job.job_name == "reply_with_ai" and first.isdigit():
            from meta_connector.models import Message

            msg = Message.objects.filter(pk=int(first)).select_related("contact").first()
            if msg:
                who = msg.contact.name or msg.contact.username or msg.contact.phone or msg.contact.platform_user_id
                target_label, target_url = f"Message from {who}", f"/channels/contacts/{msg.contact_id}/"
        elif job.job_name == "process_webhook" and first.isdigit():
            target_label, target_url = f"Webhook log #{first}", f"/channels/webhooks/logs/?q={first}"
        elif job.job_name == "ingest_document" and first.isdigit():
            target_label, target_url = f"Document #{first}", "/ai/knowledge/"
    except Exception:  # a broken link must never break the jobs page
        logger.debug("Could not describe job %s", job.pk, exc_info=True)
    return {"label": label, "icon": icon, "about": about, "target_label": target_label, "target_url": target_url}


def human_duration(ms: int | None) -> str:
    if ms is None:
        return "—"
    if ms < 1000:
        return f"{ms} ms"
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} min {rest} s"


class CoreJobMiddleware(dramatiq.Middleware):
    """Logs every Dramatiq actor execution into `core.models.JobRunLog` and manages worker DB connections."""

    def before_process_message(self, broker, message):
        close_old_connections()
        try:
            args_preview = ", ".join(repr(a) for a in (message.args or ())[:3])
            log = JobRunLog.objects.create(
                job_name=message.actor_name[:120],
                queue=message.queue_name[:80],
                status=JobRunLog.Status.RUNNING,
                message_id=str(message.message_id)[:100],
                retries=int(message.options.get("retries", 0) or 0),
                detail=args_preview[:500],
                params=_json_safe({"args": list(message.args or ()), "kwargs": dict(getattr(message, "kwargs", None) or {})}),
            )
            message.options["_core_job_log_id"] = log.pk
            message.options["_core_job_t0"] = time.monotonic()
        except Exception:
            logger.debug("Could not create JobRunLog before processing %s", message.actor_name)

    def after_process_message(self, broker, message, *, result=None, exception=None):
        log_id = message.options.get("_core_job_log_id")
        if log_id:
            t0 = message.options.get("_core_job_t0")
            duration_ms = max(0, int((time.monotonic() - t0) * 1000)) if t0 is not None else None
            status = JobRunLog.Status.FAILED if exception is not None else JobRunLog.Status.SUCCESS
            err = f"{type(exception).__name__}: {exception}"[:2000] if exception is not None else ""
            try:
                JobRunLog.objects.filter(pk=log_id).update(
                    status=status,
                    duration_ms=duration_ms,
                    error=err,
                    result="" if result is None else str(result)[:2000],
                    finished_at=timezone.now(),
                )
            except Exception:
                logger.debug("Could not finalize JobRunLog #%s", log_id)
        close_old_connections()


def install_dramatiq_middleware(broker=None) -> None:
    """Attach `CoreJobMiddleware` once to the active Dramatiq broker."""
    target = broker or dramatiq.broker.global_broker
    if target is None:
        return
    if any(isinstance(m, CoreJobMiddleware) for m in target.middleware):
        return
    target.add_middleware(CoreJobMiddleware())


def fail_stale_job_logs(max_age_minutes: int = 60) -> int:
    """Mark orphaned RUNNING job logs (e.g. from SIGKILL'd workers) as FAILED."""
    cutoff = timezone.now() - timedelta(minutes=max_age_minutes)
    return JobRunLog.objects.filter(
        status=JobRunLog.Status.RUNNING,
        started_at__lt=cutoff,
    ).update(
        status=JobRunLog.Status.FAILED,
        error="Worker interrupted or timed out before completion.",
        finished_at=timezone.now(),
    )


def prune_old_job_logs(days: int = 14) -> int:
    """Delete finished JobRunLog rows older than `days` so the table stays fast."""
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = JobRunLog.objects.filter(started_at__lt=cutoff).exclude(
        status=JobRunLog.Status.RUNNING
    ).delete()
    return deleted


def inspect_queues() -> dict[str, Any]:
    """Inspect Redis queue depths and worker heartbeats for Dramatiq queues."""
    r = _redis_client()
    if r is None:
        return {
            "redis_ok": False,
            "workers_online": 0,
            "queues": [
                {"name": q, "label": label, "pending": 0, "delayed": 0, "failed": 0}
                for q, label in KNOWN_QUEUES
            ],
        }
    queues = []
    for q, label in KNOWN_QUEUES:
        try:
            pending = int(r.llen(f"dramatiq:{q}") or 0)
            delayed = int(r.llen(f"dramatiq:{q}.DQ") or 0)
            # Dramatiq stores dead-letter messages (.XQ) in a Sorted Set, not a List.
            failed = int(r.zcard(f"dramatiq:{q}.XQ") or 0)
        except Exception:
            pending = delayed = failed = 0
        queues.append({
            "name": q,
            "label": label,
            "pending": pending,
            "delayed": delayed,
            "failed": failed,
        })
    try:
        workers_online = int(r.zcard("dramatiq:__heartbeats__") or 0)
    except Exception:
        workers_online = 0
    return {"redis_ok": True, "workers_online": workers_online, "queues": queues}


def scheduled_jobs_status() -> list[dict[str, Any]]:
    """Return unified status for all periodic system loops and cron AI triggers."""
    from google_workspace.models import GoogleAccount
    from hello_guy_ai.models import Trigger
    from meta_connector.models import MetaConfig

    r = _redis_client()
    now = timezone.now()
    rows: list[dict[str, Any]] = []

    tracked_names = ("due_followups", "daily_brief", "customer_memory", "research_task", "google_sync", "gmail_sync",
                     "reconcile_knowledge")
    last_runs = dict(
        JobRunLog.objects.filter(job_name__in=tracked_names)
        .values_list("job_name")
        .annotate(last=Max("started_at"))
    )

    sched_hb = get_heartbeat("hello_guy_scheduler", r)
    try:
        leader_active = bool(r and r.exists("hello_guy_ai:scheduler:leader"))
    except Exception:
        leader_active = False
    try:
        sched_recent = bool(sched_hb and now - sched_hb < timedelta(minutes=2))
    except TypeError:
        sched_recent = False
    rows.append({
        "key": "due_followups",
        "name": "Due Follow-ups Notifier",
        "schedule": "Every 15s (hello_guy_scheduler)",
        "category": "Core",
        "active": leader_active or sched_recent,
        "last_run": sched_hb or last_runs.get("due_followups"),
        "summary": f"{FollowUp.objects.filter(status=FollowUp.Status.PENDING, due_at__lte=now, notified_at__isnull=True).count()} due awaiting alert",
        "can_run": True,
    })

    from core.models import Brief

    today_brief_cnt = Brief.objects.filter(brief_date=timezone.localdate(now)).count()
    rows.append({
        "key": "daily_brief",
        "name": "Daily Workspace Brief & Plan",
        "schedule": "Daily 09:00 AM IST (hello_guy_scheduler)",
        "category": "Core",
        "active": leader_active,
        "last_run": last_runs.get("daily_brief"),
        "summary": f"{today_brief_cnt} brief(s) generated today",
        "can_run": True,
    })

    rows.append({
        "key": "customer_memory",
        "name": "Customer Talking Points & Project Delays",
        "schedule": "Daily 08:00 AM (hello_guy_scheduler)",
        "category": "CRM",
        "active": leader_active,
        "last_run": last_runs.get("customer_memory"),
        "summary": "Flags silent customers, late projects, unpaid invoices; tells project owners",
        "can_run": True,
    })

    from creative_studio.models import ContentIdea

    rows.append({
        "key": "content_research",
        "name": "Creative Studio · Content Research",
        "schedule": "Daily 07:00 AM (hello_guy_scheduler → worker)",
        "category": "Creative Studio",
        "active": leader_active,
        "last_run": last_runs.get("research_task"),
        "summary": f"{ContentIdea.objects.filter(status=ContentIdea.Status.PENDING).count()} idea(s) waiting for review",
        "can_run": True,
    })

    g_acc = GoogleAccount.get_solo()
    g_hb = get_heartbeat("google_sync", r)
    rows.append({
        "key": "google_sync",
        "name": "Google Calendar & Drive Sync",
        "schedule": "Every 5m (google_sync)",
        "category": "Google Workspace",
        "active": g_acc.is_connected and bool(g_hb and now - g_hb < timedelta(minutes=10)),
        "last_run": g_hb or last_runs.get("google_sync"),
        "summary": f"Account: {g_acc.email}" if g_acc.is_connected else "Google not connected",
        "can_run": g_acc.is_connected,
    })

    gmail_ready = g_acc.is_connected and ("gmail.readonly" in (g_acc.scopes or ""))
    rows.append({
        "key": "gmail_sync",
        "name": "Gmail Inbound Reply Sync",
        "schedule": "On-demand / Manual",
        "category": "Google Workspace",
        "active": gmail_ready,
        "last_run": last_runs.get("gmail_sync"),
        "summary": "Pulls inbound customer replies from Gmail" if gmail_ready else "Gmail readonly scope not connected",
        "can_run": gmail_ready,
    })

    meta_cfg = MetaConfig.get_solo()
    rows.append({
        "key": "webhook_cleanup",
        "name": "Meta Webhook Log Retention Cleanup",
        "schedule": "Every 24h",
        "category": "Meta Connector",
        "active": True,
        "last_run": meta_cfg.last_log_cleanup_at,
        "summary": f"Retention: {meta_cfg.webhook_log_retention_days} days",
        "can_run": True,
    })

    rows.append({
        "key": "reconcile_knowledge",
        "name": "AI Knowledge Base Reconcile",
        "schedule": "Every 24h (hello_guy_scheduler)",
        "category": "Hello Guy AI",
        "active": leader_active,
        "last_run": last_runs.get("reconcile_knowledge"),
        "summary": "Syncs CMS/CRM records with vector knowledge",
        "can_run": True,
    })

    for trig in Trigger.objects.filter(event=Trigger.Event.SCHEDULED).order_by("name"):
        next_at = None
        if trig.cron:
            try:
                base = trig.last_fired_at or now
                next_at = croniter(trig.cron, timezone.localtime(base)).get_next(datetime)
            except Exception:
                next_at = None
        rows.append({
            "key": f"trigger:{trig.pk}",
            "name": f"AI Trigger: {trig.name}",
            "schedule": f"Cron: {trig.cron or '—'}",
            "category": "AI Trigger",
            "active": trig.enabled,
            "last_run": trig.last_fired_at,
            "next_run": next_at,
            "summary": f"Agent: {trig.agent_id}",
            "can_run": True,
        })

    return rows


def run_customer_memory() -> str:
    """Daily: sync every busy customer's talking points, then tell owners about late projects."""
    from crm.facts import refresh_all_facts
    from pms.services import notify_project_delays

    return f"{refresh_all_facts()} new talking point(s), {notify_project_delays()} project owner(s) alerted"


def run_scheduled_job(key: str, *, request_or_user=None) -> str:
    """Execute a named scheduled job on demand and log both JobRunLog and AuditLog."""
    if key == "due_followups":
        from core.follow_ups import notify_due_follow_ups

        count = record_job_run("due_followups", "scheduler", notify_due_follow_ups)
        msg = f"Checked due follow-ups ({count} notified)."
    elif key in ("daily_brief", "daily_ai_brief"):
        from core.briefs import create_daily_workspace_brief

        brief = record_job_run("daily_brief", "scheduler", lambda: create_daily_workspace_brief(user=None, notify_users=True))
        msg = f"Generated daily workspace brief #{brief.pk}."
    elif key == "customer_memory":
        summary = record_job_run("customer_memory", "scheduler", run_customer_memory)
        msg = f"Customer memory refreshed ({summary})."
    elif key == "content_research":
        from creative_studio.tasks import research_task

        research_task.send("manual")
        msg = "Queued Creative Studio content research."
    elif key == "google_sync":
        from google_workspace import services as google

        def _sync():
            cal = google.import_calendar_events()
            files = google.pull_files()
            return f"{cal['created']} created, {cal['updated']} updated meetings, {files} drive files"

        summary = record_job_run("google_sync", "google_sync", _sync)
        msg = f"Google sync finished ({summary})."
    elif key == "gmail_sync":
        from crm.email_service import sync_inbound_emails

        count = record_job_run("gmail_sync", "google_sync", sync_inbound_emails)
        msg = f"Gmail sync finished ({count} new email(s))."
    elif key == "webhook_cleanup":
        from meta_connector.services.maintenance import cleanup_webhook_logs

        deleted = record_job_run("webhook_cleanup", "maintenance", lambda: cleanup_webhook_logs(force=True))
        msg = f"Webhook log cleanup finished ({deleted} deleted)."
    elif key == "reconcile_knowledge":
        from hello_guy_ai.tasks.actors import reconcile_knowledge

        reconcile_knowledge.send()
        msg = "Queued AI Knowledge reconcile job."
    elif key.startswith("trigger:"):
        from core.safety import int_or
        from hello_guy_ai.models import Trigger
        from hello_guy_ai.tasks.actors import fire_trigger

        tid = int_or(key.split(":", 1)[1], 0)
        if not tid or not Trigger.objects.filter(pk=tid).exists():
            raise ValueError(f"Unknown scheduled trigger: {key}")
        fire_trigger.send(tid)
        msg = f"Queued scheduled AI trigger #{tid}."
    else:
        raise ValueError(f"Unknown scheduled job: {key}")

    audit.log_event(
        request_or_user,
        app="core",
        action="job_triggered",
        target_label=key,
        target_url="/core/schedulers/",
        metadata={"message": msg},
    )
    return msg


def _file_mb(path: Path) -> float | None:
    try:
        if path.is_file():
            return round(path.stat().st_size / (1024 * 1024), 2)
        if path.is_dir():
            total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
            return round(total / (1024 * 1024), 2)
    except OSError:
        pass
    return None


def system_health_snapshot() -> dict[str, Any]:
    """Collect live health metrics across Database, Redis, Workers, Scheduler, AI, Google, and Meta."""
    from google_workspace.models import GoogleAccount
    from hello_guy_ai.models import Document, LLMModel, Run
    from meta_connector.services.maintenance import problem_webhooks

    t0 = time.monotonic()
    db_ok = True
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception:
        db_ok = False
    db_ms = round((time.monotonic() - t0) * 1000, 1)

    engine_name = str(settings.DATABASES["default"].get("ENGINE", ""))
    db_path = Path(str(settings.DATABASES["default"].get("NAME", ""))) if "sqlite" in engine_name else None
    db_mb = _file_mb(db_path) if db_path else None
    wal_mb = _file_mb(Path(f"{db_path}-wal")) if db_path else None

    queues_info = inspect_queues()
    r = _redis_client()
    sched_hb = get_heartbeat("hello_guy_scheduler", r)
    try:
        leader_exists = bool(r and r.exists("hello_guy_ai:scheduler:leader"))
    except Exception:
        leader_exists = False
    try:
        sched_recent = bool(sched_hb and timezone.now() - sched_hb < timedelta(minutes=2))
    except TypeError:
        sched_recent = False
    sched_ok = leader_exists or sched_recent
    google_hb = get_heartbeat("google_sync", r)

    chat_model = embed_model = g_acc = None
    failed_webhooks = failed_docs = active_runs = failed_jobs_24h = 0
    if db_ok:
        chat_model = LLMModel.objects.filter(kind=LLMModel.Kind.CHAT, enabled=True, is_default=True).first()
        embed_model = LLMModel.objects.filter(kind=LLMModel.Kind.EMBEDDING, enabled=True, is_default=True).first()
        g_acc = GoogleAccount.get_solo()
        failed_webhooks = problem_webhooks().count()
        failed_docs = Document.objects.filter(status=Document.Status.FAILED).count()
        active_runs = Run.objects.filter(status__in=[Run.Status.RUNNING, Run.Status.PAUSED]).count()
        failed_jobs_24h = JobRunLog.objects.filter(
            status=JobRunLog.Status.FAILED,
            started_at__gte=timezone.now() - timedelta(hours=24),
        ).count()

    milvus_path = Path(settings.BASE_DIR) / "data" / "milvus.db"
    milvus_mb = _file_mb(milvus_path)

    return {
        "db": {"ok": db_ok, "latency_ms": db_ms, "size_mb": db_mb, "wal_mb": wal_mb},
        "redis": {"ok": queues_info["redis_ok"], "workers_online": queues_info["workers_online"]},
        "scheduler": {"ok": sched_ok, "last_tick": sched_hb},
        "google_sync": {
            "ok": bool(g_acc and g_acc.is_connected and not g_acc.last_error),
            "last_tick": google_hb,
            "connected": bool(g_acc and g_acc.is_connected),
            "email": g_acc.email if g_acc else "",
            "error": g_acc.last_error if g_acc else "Database unavailable",
        },
        "ai": {
            "chat_model": chat_model,
            "embed_model": embed_model,
            "active_runs": active_runs,
            "failed_docs": failed_docs,
            "milvus_mb": milvus_mb,
        },
        "meta": {"failed_webhooks": failed_webhooks},
        "jobs": {"failed_24h": failed_jobs_24h, "queues": queues_info["queues"]},
    }
