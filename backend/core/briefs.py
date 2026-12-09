"""Global Briefs & Action Plans service: customizable categories, 1-call creation, prep & daily plans."""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from core import audit, follow_ups, notifications
from core.models import Brief, BriefCategory, FollowUp
from core.safety import safe_url

DEFAULT_CATEGORIES = [
    ("General", "fa-solid fa-file-lines", "slate"),
    ("Meeting Prep", "fa-solid fa-calendar-check", "indigo"),
    ("Customer Onboarding", "fa-solid fa-user-plus", "emerald"),
    ("Daily Plan", "fa-solid fa-sun", "amber"),
    ("EOD Recap", "fa-solid fa-moon", "violet"),
    ("Project Brief", "fa-solid fa-diagram-project", "blue"),
    ("Deal Strategy", "fa-solid fa-bullseye", "rose"),
]

_CATEGORY_ALIASES = {
    "general": "General",
    "custom": "General",
    "meeting prep": "Meeting Prep",
    "meeting_prep": "Meeting Prep",
    "customer onboarding": "Customer Onboarding",
    "customer": "Customer Onboarding",
    "crm_insight": "Deal Strategy",
    "deal strategy": "Deal Strategy",
    "daily plan": "Daily Plan",
    "daily_plan": "Daily Plan",
    "eod recap": "EOD Recap",
    "eod_recap": "EOD Recap",
    "project brief": "Project Brief",
    "project_insight": "Project Brief",
}

APP_SCOPES = [
    ("cross_module", "Cross-Module"),
    ("core", "Core"),
    ("crm", "CRM"),
    ("pms", "Projects (PMS)"),
    ("cms", "CMS Studio"),
    ("meta_connector", "Channels"),
    ("google_workspace", "Google Workspace"),
    ("hello_guy_ai", "Hello Guy AI"),
]

ALLOWED_BRIEF_TARGETS = {
    "crm.meeting",
    "crm.customer",
    "crm.opportunity",
    "pms.project",
    "pms.task",
    "meta_connector.contact",
}

logger = logging.getLogger(__name__)


def ensure_default_categories() -> None:
    """Seed built-in brief categories idempotently (cached for 1 hour)."""
    if cache.get("core:default_brief_categories_ok"):
        return
    for name, icon, color in DEFAULT_CATEGORIES:
        BriefCategory.objects.get_or_create(
            slug=slugify(name),
            defaults={"name": name, "icon": icon, "color": color, "is_active": True},
        )
    cache.set("core:default_brief_categories_ok", 1, timeout=3600)


def get_or_create_category(
    category: BriefCategory | str = "General",
    *,
    icon: str = "fa-solid fa-file-lines",
    color: str = "indigo",
    user=None,
) -> BriefCategory:
    """Resolve an existing BriefCategory or create a new custom one on demand."""
    if isinstance(category, BriefCategory):
        return category
    ensure_default_categories()
    raw = (category or "").strip() or "General"
    canonical = _CATEGORY_ALIASES.get(raw.lower(), raw)[:60]
    slug = slugify(canonical)[:70] or "general"
    valid_color = color if color in dict(BriefCategory.COLOR_CHOICES) else "indigo"
    existing = BriefCategory.objects.filter(slug=slug).first() or BriefCategory.objects.filter(name__iexact=canonical).first()
    if existing is not None:
        return existing
    obj, _ = BriefCategory.objects.get_or_create(
        slug=slug,
        defaults={
            "name": canonical,
            "icon": (icon or "fa-solid fa-file-lines")[:50],
            "color": valid_color,
            "created_by": user if getattr(user, "is_authenticated", False) else None,
        },
    )
    return obj


def model_key_for(obj) -> str:
    meta = obj._meta
    return f"{meta.app_label}.{meta.model_name}"


def resolve_target(model_key: str, object_id: str, *, user=None):
    """Resolve an allow-listed target object from 'app_label.model' and primary key."""
    key = (model_key or "").strip().lower()
    if key not in ALLOWED_BRIEF_TARGETS:
        raise ValueError(f"Unsupported brief target model: {model_key!r}")
    app_label, model_name = key.split(".", 1)
    ct = ContentType.objects.get(app_label=app_label, model=model_name)
    obj = ct.get_object_for_this_type(pk=object_id)
    if obj is None:
        raise ObjectDoesNotExist(f"{key}:{object_id} not found")
    if user is not None:
        if key == "pms.project":
            from pms.models import Project

            if not Project.objects.visible_to(user).filter(pk=obj.pk).exists():
                raise PermissionError("You do not have access to this project.")
        elif key == "pms.task":
            from pms.models import Project

            if not Project.objects.visible_to(user).filter(pk=obj.project_id).exists():
                raise PermissionError("You do not have access to this project.")
    return obj


def default_target_url(obj) -> str:
    """Return canonical detail URL for a supported target record."""
    if obj is None or getattr(obj, "pk", None) is None:
        return ""
    key = model_key_for(obj)
    mapping = {
        "crm.meeting": "crm:meeting",
        "crm.customer": "crm:customer",
        "crm.opportunity": "crm:opportunity",
        "pms.project": "pms:project",
        "pms.task": "pms:task",
        "meta_connector.contact": "dashboard-contact",
    }
    url_name = mapping.get(key)
    if not url_name:
        return ""
    try:
        return reverse(url_name, args=[obj.pk])
    except Exception:
        return ""


def normalize_points(raw: Any) -> list[str]:
    """Normalize key points / takeaways into a clean list of strings."""
    if not raw:
        return []
    if isinstance(raw, str):
        lines = [line.lstrip("-*• ").strip() for line in raw.splitlines()]
        return [line[:400] for line in lines if line]
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("title") or item.get("point") or "").strip()
        else:
            text = str(item).strip()
        if text:
            out.append(text[:400])
    return out


def normalize_next_plan(raw: Any) -> list[dict[str, Any]]:
    """Normalize action plan steps / talking points into consistent checklist dicts."""
    if not raw:
        return []
    if isinstance(raw, str):
        items: list[Any] = [line.lstrip("-*•[] ").strip() for line in raw.splitlines() if line.strip()]
    else:
        items = list(raw)

    steps: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            step_text = str(item.get("step") or item.get("title") or item.get("text") or "").strip()[:300]
            if not step_text:
                continue
            prio = str(item.get("priority") or "normal").lower()
            if prio not in ("low", "normal", "high", "urgent"):
                prio = "normal"
            steps.append({
                "step": step_text,
                "priority": prio,
                "done": bool(item.get("done", False)),
                "followup_id": item.get("followup_id") or None,
            })
        else:
            step_text = str(item).strip()[:300]
            if step_text:
                steps.append({
                    "step": step_text,
                    "priority": "normal",
                    "done": False,
                    "followup_id": None,
                })
    return steps


def normalize_metrics(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {str(k)[:40]: v for k, v in list(raw.items())[:12]}


def create_brief(
    title: str,
    *,
    category: BriefCategory | str = "General",
    source: str = Brief.Source.MANUAL,
    app_scope: str = "core",
    target=None,
    target_label: str = "",
    target_url: str = "",
    summary: str = "",
    key_points: Any = None,
    next_plan: Any = None,
    notes: str = "",
    metrics: Any = None,
    brief_date=None,
    agent_id: str = "",
    trigger_name: str = "",
    thread_id: str = "",
    run_id: str = "",
    for_user=None,
    created_by=None,
    notify_users: bool = False,
) -> Brief:
    """Universal 1-call helper to save any brief (manual, auto-hook, scheduled, or AI).

    Usable from any app:
        from core.briefs import create_brief
        create_brief("Client Call Prep", category="Meeting Prep", target=meeting, next_plan=["Agenda 1"])
    """
    clean_title = (title or "").strip()[:200]
    if not clean_title:
        raise ValueError("Brief title is required.")

    cat_obj = get_or_create_category(category, user=created_by)
    valid_sources = set(Brief.Source.values)

    ct = None
    obj_id = ""
    resolved_label = (target_label or "").strip()[:200]
    resolved_url = safe_url(target_url)[:500]
    inferred_scope = (app_scope or "").strip()
    if target is not None and getattr(target, "pk", None) is not None:
        ct = ContentType.objects.get_for_model(target.__class__)
        obj_id = str(target.pk)[:64]
        resolved_label = resolved_label or str(target)[:200]
        resolved_url = resolved_url or default_target_url(target)
        if not inferred_scope:
            inferred_scope = target._meta.app_label

    clean_summary = (summary or "").strip()
    norm_points = normalize_points(key_points)
    norm_plan = normalize_next_plan(next_plan)
    norm_metrics = normalize_metrics(metrics)

    if not clean_summary and norm_points:
        clean_summary = norm_points[0]

    row = Brief.objects.create(
        title=clean_title,
        category=cat_obj,
        source=source if source in valid_sources else Brief.Source.MANUAL,
        app_scope=(inferred_scope or "core")[:40],
        agent_id=(agent_id or "").strip()[:64],
        trigger_name=(trigger_name or "").strip()[:120],
        thread_id=str(thread_id or "").strip()[:64],
        run_id=str(run_id or "").strip()[:64],
        target_content_type=ct,
        target_object_id=obj_id,
        target_label=resolved_label,
        target_url=resolved_url,
        summary=clean_summary,
        key_points=norm_points,
        next_plan=norm_plan,
        notes=(notes or "").strip(),
        metrics=norm_metrics,
        brief_date=brief_date or timezone.localdate(),
        for_user=for_user if getattr(for_user, "is_authenticated", False) else None,
        created_by=created_by if getattr(created_by, "is_authenticated", False) else None,
    )

    if notify_users:
        notif_url = f"/core/briefs/{row.pk}/"
        notif_body = (row.summary or f"{len(norm_points)} point(s), {len(norm_plan)} step(s)")[:220]
        if row.for_user is not None:
            notifications.notify(
                row.for_user,
                title=f"{cat_obj.name}: {row.title}"[:200],
                body=notif_body,
                url=notif_url,
                category="ai" if source in (Brief.Source.AI_TOOL, Brief.Source.SCHEDULED) else "system",
                level="info",
            )
        else:
            notifications.notify_staff(
                title=f"{cat_obj.name}: {row.title}"[:200],
                body=notif_body,
                url=notif_url,
                category="ai" if source in (Brief.Source.AI_TOOL, Brief.Source.SCHEDULED) else "system",
                level="info",
            )

    if source == Brief.Source.MANUAL and created_by is not None:
        audit.log_event(
            created_by,
            app=row.app_scope,
            action="brief_created",
            target_label=row.title,
            target_url=f"/core/briefs/{row.pk}/",
        )
    return row


def briefs_for(obj, *, limit: int = 5) -> QuerySet[Brief]:
    """Return non-archived briefs attached to a specific domain record."""
    if obj is None or getattr(obj, "pk", None) is None:
        return Brief.objects.none()
    ct = ContentType.objects.get_for_model(obj.__class__)
    return (
        Brief.objects.select_related("category")
        .filter(target_content_type=ct, target_object_id=str(obj.pk))
        .exclude(status=Brief.Status.ARCHIVED)
        .order_by("-is_pinned", "-created_at")[:limit]
    )


def toggle_plan_step(brief: Brief, index: int) -> bool:
    """Flip done state of a checklist item in `next_plan` and update status."""
    steps = list(brief.next_plan or [])
    if index < 0 or index >= len(steps) or not isinstance(steps[index], dict):
        raise IndexError("Plan step index out of range.")
    new_val = not bool(steps[index].get("done"))
    steps[index] = {**steps[index], "done": new_val}
    brief.next_plan = steps
    if steps and all(s.get("done") for s in steps):
        brief.status = Brief.Status.ACTIONED
    elif brief.status == Brief.Status.NEW:
        brief.status = Brief.Status.REVIEWED
    brief.save(update_fields=["next_plan", "status", "updated_at"])
    return new_val


def convert_step_to_followup(brief: Brief, index: int, *, user, due_at=None) -> FollowUp:
    """Promote one plan step into a tracked Core FollowUp."""
    steps = list(brief.next_plan or [])
    if index < 0 or index >= len(steps) or not isinstance(steps[index], dict):
        raise IndexError("Plan step index out of range.")
    item = steps[index]
    existing_fu_id = item.get("followup_id")
    if existing_fu_id:
        existing_fu = FollowUp.objects.filter(pk=existing_fu_id).first()
        if existing_fu is not None:
            return existing_fu
    when = due_at or (timezone.now() + timedelta(hours=4))
    prio = item.get("priority") if item.get("priority") in ("low", "normal", "high", "urgent") else "normal"

    customer = None
    opportunity = None
    target = brief.target_object
    if target is not None:
        key = model_key_for(target)
        if key == "crm.customer":
            customer = target
        elif key == "crm.opportunity":
            opportunity = target
            customer = getattr(target, "customer", None)
        elif key == "crm.meeting":
            customer = getattr(target, "customer", None)
            opportunity = getattr(target, "opportunity", None)

    fu = follow_ups.schedule_follow_up(
        title=item["step"][:200],
        due_at=when,
        priority=prio,
        note=f"From brief: {brief.title}",
        assigned_to=user,
        created_by=user,
        customer=customer,
        opportunity=opportunity,
        related_label=brief.target_label or brief.title,
        related_url=brief.safe_target_url or f"/core/briefs/{brief.pk}/",
        entity_type="core.brief",
        entity_id=str(brief.pk),
        notify_now=False,
    )
    steps[index] = {**item, "followup_id": fu.pk}
    brief.next_plan = steps
    brief.status = Brief.Status.ACTIONED
    brief.save(update_fields=["next_plan", "status", "updated_at"])
    return fu


def create_meeting_prep(
    meeting,
    *,
    user=None,
    source: str = Brief.Source.MANUAL,
    notify_users: bool = False,
) -> Brief:
    """Create a pre-meeting prep brief (agenda topics, open deals, emails & follow-ups)."""
    from crm.models import Activity, EmailMessage, Opportunity

    customer = getattr(meeting, "customer", None)
    opp = getattr(meeting, "opportunity", None)

    points: list[str] = []
    plan_steps: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}

    if meeting.description:
        points.append(f"Agenda / Notes: {meeting.description[:240]}")
    if customer is not None:
        from crm import facts as customer_facts

        try:
            customer_facts.refresh_facts(customer)
        except Exception:  # prep must still be built if a rule breaks
            logger.exception("Could not refresh talking points for customer %s", customer.pk)
        for fact in customer_facts.talking_points(customer, limit=6):
            points.append(f"Talking point ({fact.get_kind_display()}): {fact.text}")
            if fact.importance >= 3:
                plan_steps.append({"step": f"Raise: {fact.text[:160]}", "priority": "high"})
        open_opps_qs = Opportunity.objects.filter(customer=customer, status__in=Opportunity.OPEN)
        metrics["open_deals"] = open_opps_qs.count()
        open_opps = list(open_opps_qs.order_by("-created_at")[:5])
        if open_opps:
            deal_summary = ", ".join(f"{o.title} ({o.get_status_display()})" for o in open_opps[:3])
            points.append(f"Active CRM deals: {deal_summary}")
        recent_emails = list(EmailMessage.objects.filter(customer=customer).order_by("-sent_at", "-created_at")[:3])
        if recent_emails:
            points.append(f"Latest email: \"{recent_emails[0].subject}\" ({recent_emails[0].direction})")
        recent_acts = list(Activity.objects.filter(customer=customer).order_by("-created_at")[:3])
        for act in recent_acts[:2]:
            points.append(f"Recent CRM activity ({act.get_kind_display()}): {act.body[:180]}")

        pending_fu_qs = FollowUp.objects.filter(customer=customer, status=FollowUp.Status.PENDING)
        metrics["pending_followups"] = pending_fu_qs.count()
        pending_fu = list(pending_fu_qs.order_by("due_at")[:4])
        for fu in pending_fu:
            plan_steps.append({"step": f"Confirm pending follow-up: {fu.title}", "priority": fu.priority})

        from crm.models import Meeting
        from pms.models import Task

        last_mtg = (
            Meeting.objects.filter(customer=customer, status=Meeting.Status.DONE).exclude(outcome="").order_by("-start_at").first()
        )
        if last_mtg:
            points.append(f"Last meeting ({timezone.localtime(last_mtg.start_at):%d %b}) outcome: {last_mtg.outcome[:240]}")
        overdue_tasks_qs = Task.objects.filter(project__customer=customer, due_date__lt=timezone.localdate()).exclude(
            status__in=(Task.Status.DONE, Task.Status.CANCELLED)
        )
        metrics["overdue_tasks"] = overdue_tasks_qs.count()
        overdue_tasks = list(overdue_tasks_qs.order_by("due_date")[:5])
        for t in overdue_tasks:
            plan_steps.append({"step": f"Issue: overdue task [{t.code}] {t.title} (due {t.due_date:%d %b})", "priority": "urgent"})

    if opp is not None:
        plan_steps.append({"step": f"Align next stage & timeline for: {opp.title}", "priority": "high"})
        if opp.effective_value:
            metrics["deal_value"] = int(opp.effective_value)

    for line in (meeting.description or "").splitlines():
        clean = line.lstrip("-*• ").strip()
        if clean:
            plan_steps.append({"step": f"Cover topic: {clean}", "priority": "normal"})

    plan_steps.extend([
        {"step": "Confirm owners, deadline, and next steps before closing call", "priority": "high"},
        {"step": "Save post-meeting outcome & next follow-up date", "priority": "normal"},
    ])

    local_start = timezone.localtime(meeting.start_at)
    note_lines = [
        f"Title: {meeting.title}",
        f"Scheduled: {local_start:%a, %d %b %Y · %I:%M %p}",
    ]
    if customer is not None:
        note_lines.append(f"Customer: {customer.name}" + (f" ({customer.company})" if customer.company else ""))
    if opp is not None:
        note_lines.append(f"Opportunity: {opp.title} ({opp.get_status_display()})")

    summary = (
        f"Prep brief for {meeting.title} at {local_start:%I:%M %p}"
        + (f" with {customer.name}" if customer else "")
        + f" · {len(plan_steps)} topic(s) to cover."
    )

    return create_brief(
        title=f"Meeting Prep · {meeting.title}",
        category="Meeting Prep",
        source=source,
        app_scope="crm",
        target=meeting,
        target_label=meeting.title,
        summary=summary,
        key_points=points or ["Review customer goals and align concrete next deliverables."],
        next_plan=plan_steps,
        notes="\n".join(note_lines),
        metrics=metrics,
        brief_date=local_start.date(),
        created_by=user,
        notify_users=notify_users,
    )


def create_customer_brief(
    customer,
    *,
    user=None,
    source: str = Brief.Source.MANUAL,
    notify_users: bool = False,
) -> Brief:
    """Create a Customer Onboarding / Account Brief when a customer is added or refreshed."""
    from crm.models import Meeting, Opportunity

    opps = list(Opportunity.objects.filter(customer=customer, status__in=Opportunity.OPEN))
    pending_fu = list(FollowUp.objects.filter(customer=customer, status=FollowUp.Status.PENDING).order_by("due_at")[:5])
    next_mtg = (
        Meeting.objects.filter(customer=customer, status=Meeting.Status.SCHEDULED, start_at__gte=timezone.now())
        .order_by("start_at")
        .first()
    )

    points = [
        f"Source: {customer.get_source_display()}" + (f" · Company: {customer.company}" if customer.company else ""),
        f"Open deals: {len(opps)}, Pending follow-ups: {len(pending_fu)}.",
    ]
    if next_mtg:
        points.append(f"Next scheduled meeting: {next_mtg.title} on {timezone.localtime(next_mtg.start_at):%d %b %I:%M %p}.")

    plan_steps: list[dict[str, Any]] = []
    if source == Brief.Source.AUTO and not opps:
        plan_steps.extend([
            {"step": f"Qualify {customer.name}'s goals, budget & timeline", "priority": "high"},
            {"step": "Send intro email or WhatsApp welcome message", "priority": "normal"},
            {"step": "Create first Opportunity or discovery Meeting", "priority": "normal"},
        ])
    else:
        for o in opps[:3]:
            plan_steps.append({"step": f"Advance deal: {o.title} ({o.get_status_display()})", "priority": "high"})
        for fu in pending_fu[:3]:
            plan_steps.append({"step": f"Follow-up: {fu.title}", "priority": fu.priority})
    if not plan_steps:
        plan_steps.append({"step": f"Schedule quarterly check-in with {customer.name}", "priority": "normal"})

    category = "Customer Onboarding" if source == Brief.Source.AUTO else "Deal Strategy"
    title_prefix = "Customer Onboarding" if source == Brief.Source.AUTO else "Customer Brief"
    return create_brief(
        title=f"{title_prefix} · {customer.name}",
        category=category,
        source=source,
        app_scope="crm",
        target=customer,
        target_label=customer.name,
        summary=f"{customer.name} · {len(opps)} open deal(s) · {len(pending_fu)} pending follow-up(s).",
        key_points=points,
        next_plan=plan_steps,
        metrics={"open_deals": len(opps), "pending_followups": len(pending_fu)},
        created_by=user,
        notify_users=notify_users,
    )


def create_opportunity_brief(opp, *, user=None, source: str = Brief.Source.MANUAL) -> Brief:
    """Build a focused deal win brief & next plan for a CRM Opportunity."""
    pending_fu = list(FollowUp.objects.filter(opportunity=opp, status=FollowUp.Status.PENDING).order_by("due_at")[:4])
    points = [f"Stage: {opp.get_status_display()} · Customer: {opp.customer.name}"]
    if opp.effective_value:
        points.append(f"Estimated value: {opp.currency_symbol}{int(opp.effective_value):,}")
    if opp.expected_close_date:
        points.append(f"Expected close: {opp.expected_close_date:%d %b %Y}")

    plan_steps = [{"step": f"Pending follow-up: {fu.title}", "priority": fu.priority} for fu in pending_fu]
    plan_steps.append({"step": f"Advance \"{opp.title}\" to next milestone with clear decision date", "priority": "high"})

    return create_brief(
        title=f"Deal Strategy · {opp.title}",
        category="Deal Strategy",
        source=source,
        app_scope="crm",
        target=opp,
        target_label=opp.title,
        summary=f"{opp.get_status_display()} · {opp.customer.name} · {len(pending_fu)} pending follow-up(s).",
        key_points=points,
        next_plan=plan_steps,
        metrics={"pending_followups": len(pending_fu), "value": int(opp.effective_value or 0)},
        created_by=user,
    )


def create_project_brief(project, *, user=None, source: str = Brief.Source.MANUAL) -> Brief:
    """Build a project brief & next priority task checklist from PMS data."""
    from pms.models import Task

    tasks = list(project.tasks.select_related("assignee").order_by("due_date", "pk"))
    today = timezone.localdate()
    total = len(tasks)
    done_cnt = sum(1 for t in tasks if t.status == Task.Status.DONE)
    overdue = [t for t in tasks if t.due_date and t.due_date < today and t.status not in (Task.Status.DONE, Task.Status.CANCELLED)]
    in_prog = [t for t in tasks if t.status in (Task.Status.WORKING, Task.Status.REVIEW)]
    todo = [t for t in tasks if t.status == Task.Status.OPEN]

    points = [f"Progress: {done_cnt}/{total} task(s) completed ({project.get_status_display()})."]
    if overdue:
        points.append(f"Overdue risk: {len(overdue)} task(s) past due ({', '.join(t.title for t in overdue[:3])}).")
    if project.due_date:
        points.append(f"Target due date: {project.due_date:%d %b %Y}.")

    plan_steps: list[dict[str, Any]] = []
    for t in overdue[:3]:
        plan_steps.append({"step": f"Unblock overdue task [{t.code}]: {t.title}", "priority": "urgent"})
    for t in in_prog[:3]:
        plan_steps.append({"step": f"Finish in-progress task [{t.code}]: {t.title}", "priority": "high"})
    for t in todo[:2]:
        plan_steps.append({"step": f"Start queued task [{t.code}]: {t.title}", "priority": "normal"})
    if not plan_steps:
        plan_steps.append({"step": "All tasks complete — verify final client delivery", "priority": "normal"})

    return create_brief(
        title=f"Project Brief · {project.name}",
        category="Project Brief",
        source=source,
        app_scope="pms",
        target=project,
        target_label=project.name,
        summary=f"{done_cnt}/{total} done · {len(overdue)} overdue · {len(in_prog)} in progress.",
        key_points=points,
        next_plan=plan_steps,
        metrics={"total_tasks": total, "done": done_cnt, "overdue": len(overdue), "in_progress": len(in_prog)},
        created_by=user,
    )


def create_daily_workspace_brief(
    *,
    category_name: str = "Daily Plan",
    user=None,
    notify_users: bool = True,
) -> Brief:
    """Generate a cross-app daily briefing covering Follow-ups, CRM deals, Meetings & PMS Tasks."""
    from crm.models import Meeting, Opportunity
    from hello_guy_ai.models import Thread
    from pms.models import Task

    now = timezone.now()
    tz = timezone.get_current_timezone()
    today = timezone.localdate(now)
    day_start = datetime.combine(today, time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)

    overdue_qs = FollowUp.objects.filter(status=FollowUp.Status.PENDING, due_at__lt=now)
    overdue_count = overdue_qs.count()
    overdue_fus = list(overdue_qs.order_by("due_at")[:5])

    today_qs = FollowUp.objects.filter(status=FollowUp.Status.PENDING, due_at__gte=day_start, due_at__lt=day_end)
    today_fu_count = today_qs.count()
    today_fus = list(today_qs.order_by("due_at")[:5])

    completed_today = FollowUp.objects.filter(status=FollowUp.Status.DONE, completed_at__gte=day_start, completed_at__lt=day_end).count()
    meetings_qs = Meeting.objects.filter(status=Meeting.Status.SCHEDULED, start_at__gte=day_start, start_at__lt=day_end)
    meetings_count = meetings_qs.count()
    meetings_today = list(meetings_qs.order_by("start_at")[:5])

    open_opps = Opportunity.objects.filter(status__in=Opportunity.OPEN).count()
    due_tasks_qs = Task.objects.exclude(status__in=(Task.Status.DONE, Task.Status.CANCELLED)).filter(due_date__lte=today)
    due_tasks_count = due_tasks_qs.count()
    due_tasks = list(due_tasks_qs.order_by("due_date")[:5])
    waiting_chats = Thread.objects.filter(needs_human=True).count()

    points = [
        f"Follow-ups: {overdue_count} overdue, {today_fu_count} due today, {completed_today} completed today.",
        f"CRM: {open_opps} open opportunities · {meetings_count} meeting(s) today · {waiting_chats} waiting chat(s).",
        f"Projects: {due_tasks_count} task(s) due or overdue.",
    ]

    plan_steps: list[dict[str, Any]] = []
    for mtg in meetings_today[:3]:
        plan_steps.append({
            "step": f"Prepare for {timezone.localtime(mtg.start_at):%I:%M %p} meeting: {mtg.title}",
            "priority": "high",
        })
    for fu in overdue_fus[:3]:
        plan_steps.append({"step": f"Clear overdue follow-up: {fu.title}", "priority": "urgent"})
    for t in due_tasks[:3]:
        plan_steps.append({"step": f"Work on PMS task [{t.code}]: {t.title}", "priority": "high"})
    if waiting_chats:
        plan_steps.append({"step": f"Respond to {waiting_chats} waiting live chat conversation(s)", "priority": "high"})
    if not plan_steps:
        plan_steps.append({"step": "Queues clear — focus on outbound outreach or deep project work", "priority": "normal"})

    is_eod = category_name.lower().startswith("eod")
    prefix = "EOD Recap" if is_eod else "Daily Action Plan"
    summary = (
        f"{meetings_count} meeting(s) · {overdue_count} overdue follow-up(s) · "
        f"{due_tasks_count} task(s) due · {completed_today} completed today."
    )

    return create_brief(
        title=f"{prefix} · {today:%d %b %Y}",
        category=category_name,
        source=Brief.Source.MANUAL if user else Brief.Source.SCHEDULED,
        app_scope="cross_module",
        summary=summary,
        key_points=points,
        next_plan=plan_steps,
        metrics={
            "meetings_today": meetings_count,
            "overdue_followups": overdue_count,
            "today_followups": today_fu_count,
            "completed_today": completed_today,
            "open_deals": open_opps,
            "tasks_due": due_tasks_count,
        },
        brief_date=today,
        for_user=user,
        created_by=user,
        notify_users=notify_users,
    )


def prune_old_briefs(days: int = 90) -> int:
    """Remove unpinned briefs older than `days`."""
    cutoff = timezone.now() - timedelta(days=max(7, int(days)))
    deleted, _ = Brief.objects.filter(is_pinned=False, created_at__lt=cutoff).delete()
    return deleted
