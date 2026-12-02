"""AI tools over PMS projects and milestones (autodiscovered by hello_guy_ai).

Milestones are top-level group tasks; the team adds their own subtasks under them.
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

from django.contrib.auth import get_permission_codename
from django.utils import timezone

from crm import services as crm_services
from crm.models import Opportunity
from hello_guy_ai import ToolError, current_context, tool
from pms.models import Project, Task


def _require(action: str, model) -> None:
    user = current_context().user
    if not user.has_perm(f"{model._meta.app_label}.{get_permission_codename(action, model._meta)}"):
        raise ToolError(f"You don't have permission to {action} {model._meta.verbose_name_plural}.")


def _clean_milestones(milestones: list[dict]) -> list[dict]:
    out = []
    for i, m in enumerate(milestones or [], start=1):
        title = str((m or {}).get("title") or "").strip()
        if not title:
            raise ToolError(f"Milestone {i}: title is required.")
        try:
            due = date.fromisoformat(str(m["due_date"])) if m.get("due_date") else None
            hours = Decimal(str(m.get("hours") or 0))
        except (ValueError, InvalidOperation):
            raise ToolError(f"Milestone {i}: due_date must be YYYY-MM-DD and hours a number.") from None
        if not hours.is_finite() or hours < 0:
            raise ToolError(f"Milestone {i}: hours must be a finite non-negative number.")
        out.append({"title": title[:255], "description": str(m.get("description") or "")[:5000],
                    "due_date": due, "hours": hours})
    if len(out) > 20:
        raise ToolError("At most 20 milestones; put the detail in subtasks.")
    return out


def _confirm_start(args: dict) -> str:
    names = "\n".join(f"- {m.get('title')} (due {m.get('due_date') or '—'}, {m.get('hours') or 0}h)"
                      for m in (args.get("milestones") or []) if isinstance(m, dict))
    return f"Start a PMS project from opportunity {args.get('reference')}?\n{names or '- 4 standard milestones'}"


@tool(requires_confirmation=True, confirm_prompt=_confirm_start)
def start_project(reference: str, milestones: list[dict] | None = None) -> dict:
    """Create the delivery project for a WON opportunity (returns the existing one if already started).
    milestones: [{"title", "description", "due_date": "YYYY-MM-DD", "hours"}], in delivery order; leave empty
    for four standard milestones. The team adds subtasks under each milestone themselves."""
    _require("add", Project)
    _require("add", Task)
    _require("view", Opportunity)
    opp = Opportunity.objects.select_related("customer").filter(reference=reference.strip()).first()
    if opp is None:
        raise ToolError(f"No opportunity {reference!r}. Call list_opportunities first.")
    if opp.status != Opportunity.Status.WON:
        raise ToolError(f"Opportunity is '{opp.get_status_display()}'. Mark it Won before starting the project.")
    already = opp.pms_projects.exists()
    project = crm_services.convert_opportunity_to_project(
        opp, user=current_context().user, milestones=_clean_milestones(milestones or [])
    )
    return {"project_id": project.pk, "name": project.name, "already_existed": already,
            "milestones": list(project.tasks.filter(parent=None).values_list("title", flat=True))}


def _confirm_add(args: dict) -> str:
    names = "\n".join(f"- {m.get('title')}" for m in (args.get("milestones") or []) if isinstance(m, dict))
    return f"Add milestones to project #{args.get('project_id')}?\n{names}"


@tool(requires_confirmation=True, confirm_prompt=_confirm_add)
def add_milestones(project_id: int, milestones: list[dict]) -> dict:
    """Add milestones (top-level group tasks) to an existing project.
    milestones: [{"title", "description", "due_date": "YYYY-MM-DD", "hours"}]."""
    _require("add", Task)
    project = Project.objects.visible_to(current_context().user).filter(pk=project_id).first()
    if project is None:
        raise ToolError(f"No project #{project_id}. Call list_projects first.")
    rows = _clean_milestones(milestones)
    if not rows:
        raise ToolError("Give at least one milestone.")
    for m in rows:
        Task.objects.create(project=project, title=m["title"], description=m["description"], is_group=True,
                            due_date=m["due_date"], expected_hours=m["hours"], assignee=project.owner)
    return {"project_id": project.pk, "added": [m["title"] for m in rows]}


@tool
def list_projects(status: str = "active") -> list[dict]:
    """List PMS projects (status: active, on_hold, completed, cancelled, or 'all') with customer and due date."""
    _require("view", Project)
    qs = Project.objects.visible_to(current_context().user).select_related("customer", "opportunity")
    if status != "all":
        qs = qs.filter(status=status)
    return [{"id": p.pk, "name": p.name, "status": p.status, "customer": p.customer.name if p.customer else None,
             "opportunity": p.opportunity.reference if p.opportunity else None,
             "due_date": p.due_date.isoformat() if p.due_date else None} for p in qs[:30]]


@tool
def get_project(project_id: int) -> dict:
    """One project's milestones and tasks with status, assignee, due date, progress % and hours, plus overdue items."""
    _require("view", Project)
    project = Project.objects.visible_to(current_context().user).filter(pk=project_id).first()
    if project is None:
        raise ToolError(f"No project #{project_id}. Call list_projects first.")
    today = timezone.localdate()
    rows = project.task_rows()[:150]
    return {
        "id": project.pk, "name": project.name, "status": project.status,
        "due_date": project.due_date.isoformat() if project.due_date else None,
        "tasks": [{"code": r["task"].code, "title": r["task"].title, "depth": r["depth"], "status": r["task"].status,
                   "assignee": r["task"].assignee.get_username() if r["task"].assignee else None,
                   "due_date": r["task"].due_date.isoformat() if r["task"].due_date else None,
                   "progress": r["progress"], "hours": f"{r['actual_hours']}/{r['expected_hours']}"} for r in rows],
        "overdue": [r["task"].title for r in rows if r["task"].due_date and r["task"].due_date < today
                    and r["task"].status not in (Task.Status.DONE, Task.Status.CANCELLED)],
    }


OPEN_STATUSES = (Task.Status.OPEN, Task.Status.WORKING, Task.Status.REVIEW)


def _task(code_or_id: str) -> Task:
    """Task by id or code ("TASK-2026-00012" / "SUB-TASK-2026-00012"), only in projects the user can see."""
    import re

    text = str(code_or_id).strip()
    if text.isascii() and text.isdigit():
        pk = int(text)
    elif m := re.fullmatch(r"(?:SUB-)?TASK-\d{4}-(\d+)", text, re.IGNORECASE):
        pk = int(m.group(1))
    else:
        raise ToolError(f"No task {code_or_id!r}. Pass a task ID or code like TASK-2026-00012.")
    visible = Project.objects.visible_to(current_context().user)
    task = Task.objects.select_related("project", "assignee").filter(pk=pk, project__in=visible).first()
    if task is None:
        raise ToolError(f"No task {code_or_id!r}. Call list_tasks or get_project first.")
    return task


def _user(name: str):
    from django.contrib.auth import get_user_model
    from django.db.models import Q

    name = name.strip()
    found = list(get_user_model().objects.filter(is_active=True, is_staff=True).filter(
        Q(username__iexact=name) | Q(first_name__iexact=name) | Q(email__iexact=name))[:2])
    if len(found) != 1:
        raise ToolError(f"Team member {name!r} not found (or ambiguous). Use their username.")
    return found[0]


def _health(project: Project, today: date, *, preloaded_fus: list | None = None) -> dict:
    from core.models import FollowUp

    tasks = list(project.tasks.select_related("assignee"))
    leaves = [t for t in tasks if not t.is_group or not any(c.parent_id == t.pk for c in tasks)]
    live = [t for t in leaves if t.status != Task.Status.CANCELLED]
    done = sum(t.status == Task.Status.DONE for t in live)
    progress = round(done * 100 / len(live)) if live else 0
    open_tasks = [t for t in tasks if t.status in OPEN_STATUSES]
    overdue = [t for t in open_tasks if t.due_date and t.due_date < today]
    review = [t for t in open_tasks if t.status == Task.Status.REVIEW]
    unassigned = [t for t in open_tasks if not t.assignee_id and not t.is_group]
    no_date = [t for t in open_tasks if not t.due_date and not t.is_group]
    over_hours = [t for t in tasks if t.expected_hours and t.actual_hours > t.expected_hours]
    soon = [t for t in tasks if t.parent_id is None and t.status in OPEN_STATUSES and t.due_date
            and today <= t.due_date <= today + timedelta(days=7)]
    if preloaded_fus is not None:
        customer_fus = preloaded_fus[:5]
    else:
        customer_fus = list(FollowUp.objects.filter(customer_id=project.customer_id, status=FollowUp.Status.PENDING)
                            .order_by("due_at")[:5]) if project.customer_id else []

    issues = []
    if project.due_date and project.due_date < today and project.status == Project.Status.ACTIVE:
        issues.append(f"Project is past its due date ({project.due_date:%d %b}).")
    elif project.due_date and live:
        days_left = (project.due_date - today).days
        start_d = project.start_date or timezone.localdate(project.created_at)
        total_days = max(1, (project.due_date - start_d).days)
        expected = round(100 * (1 - days_left / total_days))
        if expected - progress >= 20:
            issues.append(f"Behind schedule: {progress}% done but {expected}% of the time has passed ({days_left} days left).")
    issues += [f"Overdue: [{t.code}] {t.title} (due {t.due_date:%d %b}, {t.assignee or 'unassigned'})" for t in overdue[:8]]
    issues += [f"Waiting for review: [{t.code}] {t.title}" for t in review[:5]]
    issues += [f"Over estimate: [{t.code}] {t.title} ({t.actual_hours}h of {t.expected_hours}h)" for t in over_hours[:5]]
    if unassigned:
        issues.append(f"{len(unassigned)} open task(s) have no assignee: " + ", ".join(t.title for t in unassigned[:4]))
    if no_date:
        issues.append(f"{len(no_date)} open task(s) have no due date.")
    if project.status == Project.Status.ACTIVE and not tasks:
        issues.append("No milestones or tasks planned yet.")
    return {
        "id": project.pk, "name": project.name, "status": project.status,
        "customer": project.customer.name if project.customer_id else None,
        "progress": progress, "tasks_done": f"{done}/{len(live)}",
        "due_date": project.due_date.isoformat() if project.due_date else None,
        "hours": f"{sum(t.actual_hours for t in leaves)}/{sum(t.expected_hours for t in leaves)}",
        "milestones_due_7_days": [f"{t.title} ({t.due_date:%d %b})" for t in soon],
        "customer_follow_ups": [f"{f.title} (due {timezone.localtime(f.due_at):%d %b})" for f in customer_fus],
        "issues": issues,
    }


@tool
def project_health(project_id: int = 0) -> list[dict]:
    """Status report with ISSUES for one project (project_id) or every active project (0): progress, schedule
    vs time passed, overdue tasks, tasks waiting for review, over-estimate hours, unassigned/undated tasks,
    milestones due in 7 days and the customer's pending follow-ups."""
    from core.models import FollowUp

    _require("view", Project)
    qs = Project.objects.visible_to(current_context().user).select_related("customer").prefetch_related("tasks__assignee")
    qs = qs.filter(pk=project_id) if project_id else qs.filter(status=Project.Status.ACTIVE)
    projects = list(qs[:20])
    cust_ids = {p.customer_id for p in projects if p.customer_id}
    fus_by_cust: dict[int, list] = {}
    if cust_ids:
        for fu in FollowUp.objects.filter(customer_id__in=cust_ids, status=FollowUp.Status.PENDING).order_by("due_at"):
            fus_by_cust.setdefault(fu.customer_id, []).append(fu)
    today = timezone.localdate()
    rows = [_health(p, today, preloaded_fus=fus_by_cust.get(p.customer_id, [])) for p in projects]
    if project_id and not rows:
        raise ToolError(f"No project #{project_id}. Call list_projects first.")
    return rows


@tool
def list_tasks(
    project_id: int = 0,
    assignee: str = "",
    status: Literal["open", "overdue", "review", "due_this_week", "done", "all"] = "open",
    limit: int = 30,
) -> list[dict]:
    """Tasks across projects (or one project), filtered by assignee username and status. 'open' = not done/cancelled."""
    _require("view", Task)
    today = timezone.localdate()
    qs = Task.objects.filter(project__in=Project.objects.visible_to(current_context().user)).select_related("project", "assignee", "parent")
    if project_id:
        qs = qs.filter(project_id=project_id)
    if assignee.strip():
        qs = qs.filter(assignee=_user(assignee))
    qs = {
        "open": qs.filter(status__in=OPEN_STATUSES),
        "overdue": qs.filter(status__in=OPEN_STATUSES, due_date__lt=today),
        "review": qs.filter(status=Task.Status.REVIEW),
        "due_this_week": qs.filter(status__in=OPEN_STATUSES, due_date__gte=today, due_date__lte=today + timedelta(days=7)),
        "done": qs.filter(status=Task.Status.DONE),
        "all": qs,
    }[status]
    return [{"code": t.code, "title": t.title, "project": t.project.name, "milestone": t.parent.title if t.parent else None,
             "status": t.status, "priority": t.priority, "assignee": t.assignee.get_username() if t.assignee else None,
             "due_date": t.due_date.isoformat() if t.due_date else None, "hours": f"{t.actual_hours}/{t.expected_hours}"}
            for t in qs.order_by("due_date", "pk")[: max(1, min(int(limit), 100))]]


def _confirm_create_task(args: dict) -> str:
    return (f"Add task '{args.get('title')}' to project #{args.get('project_id')}"
            + (f" under {args.get('milestone_code')}" if args.get("milestone_code") else "")
            + (f", assigned to {args.get('assignee')}" if args.get("assignee") else "")
            + (f", due {args.get('due_date')}" if args.get("due_date") else "") + "?")


@tool(requires_confirmation=True, confirm_prompt=_confirm_create_task)
def create_task(
    project_id: int,
    title: str,
    milestone_code: str = "",
    description: str = "",
    assignee: str = "",
    due_date: str = "",
    hours: float = 0,
    priority: Literal["low", "medium", "high", "urgent"] = "medium",
) -> dict:
    """Add a task to a project, under a milestone/task (milestone_code, e.g. TASK-2026-00012) or top level."""
    _require("add", Task)
    project = Project.objects.visible_to(current_context().user).filter(pk=project_id).first()
    if project is None:
        raise ToolError(f"No project #{project_id}. Call list_projects first.")
    parent = _task(milestone_code) if milestone_code.strip() else None
    if parent and parent.project_id != project.pk:
        raise ToolError("That milestone belongs to another project.")
    [m] = _clean_milestones([{"title": title, "description": description, "due_date": due_date, "hours": hours}])
    task = Task(project=project, parent=parent, title=m["title"], description=m["description"],
                due_date=m["due_date"], expected_hours=m["hours"], priority=priority,
                assignee=_user(assignee) if assignee.strip() else None)
    try:
        task.full_clean()
    except Exception as exc:
        raise ToolError(f"Invalid task: {exc}") from None
    task.save()
    if parent and not parent.is_group:
        parent.is_group = True
        parent.save(update_fields=["is_group", "updated_at"])
    return {"code": task.code, "title": task.title, "project": project.name}


def _confirm_update_task(args: dict) -> str:
    changes = ", ".join(
        f"{k} → {args[k]}"
        for k in ("status", "assignee", "due_date", "actual_hours", "priority")
        if (args.get(k) not in ("", None) and not (k == "actual_hours" and float(args[k]) < 0))
    )
    return f"Update task {args.get('task')}: {changes or 'no changes'}?"


@tool(requires_confirmation=True, confirm_prompt=_confirm_update_task)
def update_task(
    task: str,
    status: Literal["", "open", "working", "review", "done", "cancelled"] = "",
    assignee: str = "",
    due_date: str = "",
    actual_hours: float | None = None,
    priority: Literal["", "low", "medium", "high", "urgent"] = "",
) -> dict:
    """Change a task's status, assignee (username), due date (YYYY-MM-DD), hours spent or priority.
    `task` is its code (TASK-2026-00012) or id. Leave a field empty to keep it."""
    _require("change", Task)
    t = _task(task)
    fields = []
    if status:
        t.status = status
        fields.append("status")
    if assignee.strip():
        t.assignee = _user(assignee)
        fields.append("assignee")
    if due_date.strip():
        try:
            t.due_date = date.fromisoformat(due_date.strip())
        except ValueError:
            raise ToolError("due_date must be YYYY-MM-DD.") from None
        fields.append("due_date")
    if actual_hours is not None and actual_hours >= 0:
        dec_hours = Decimal(str(actual_hours))
        if not dec_hours.is_finite():
            raise ToolError("actual_hours must be finite.")
        t.actual_hours = dec_hours
        fields.append("actual_hours")
    if priority:
        t.priority = priority
        fields.append("priority")
    if not fields:
        raise ToolError("Nothing to change.")
    try:
        t.full_clean()
    except Exception as exc:
        raise ToolError(f"Invalid task update: {exc}") from None
    t.save(update_fields=[*fields, "updated_at"])
    return {"code": t.code, "title": t.title, "status": t.status,
            "assignee": t.assignee.get_username() if t.assignee else None,
            "due_date": t.due_date.isoformat() if t.due_date else None}
