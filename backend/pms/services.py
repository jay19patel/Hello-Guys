"""PMS services: bulk outline tree creation, time logs, Kanban board."""

from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.db.models.functions import Greatest
from django.utils import timezone

from pms.models import Project, Task, TimeLog

MAX_TREE_ROWS = 200


@transaction.atomic
def create_tree(project: Project, parent: Task | None, rows: list[dict]) -> list[Task]:
    """Create a tree of tasks in outline order, all-or-nothing."""
    if parent is not None and parent.project_id != project.pk:
        raise ValidationError("Parent task must belong to this project.")
    if not isinstance(rows, list) or not rows:
        raise ValidationError("Provide at least one task row.")
    if len(rows) > MAX_TREE_ROWS:
        raise ValidationError(f"At most {MAX_TREE_ROWS} tasks can be added at once.")

    User = get_user_model()
    active_users = {str(u.pk): u for u in User.objects.filter(is_active=True)}

    stack: list[Task | None] = [parent]
    created: list[Task] = []

    for idx, raw in enumerate(rows, start=1):
        if not isinstance(raw, dict):
            raise ValidationError(f"Row {idx}: invalid row format.")

        level = raw.get("level")
        if isinstance(level, bool) or not isinstance(level, int) or level < 0 or level >= len(stack):
            raise ValidationError(f"Row {idx}: invalid indent level (can indent at most one level deeper than the row above).")

        title = str(raw.get("title") or "").strip()
        if not title:
            raise ValidationError(f"Row {idx}: title is required.")
        if len(title) > 255:
            raise ValidationError(f"Row {idx}: title must be 255 characters or fewer.")

        assignee = None
        raw_assignee = raw.get("assignee")
        if raw_assignee not in (None, ""):
            assignee = active_users.get(str(raw_assignee))
            if assignee is None:
                raise ValidationError(f"Row {idx}: assignee must be an active user.")

        due_date = None
        raw_due = str(raw.get("due_date") or "").strip()
        if raw_due:
            try:
                due_date = date.fromisoformat(raw_due)
            except ValueError:
                raise ValidationError(f"Row {idx}: invalid due date.") from None

        hours = Decimal("0.00")
        raw_hours = raw.get("hours")
        if raw_hours not in (None, ""):
            try:
                hours = Decimal(str(raw_hours))
            except (InvalidOperation, ValueError):
                raise ValidationError(f"Row {idx}: estimated hours must be a number.") from None
            if not hours.is_finite() or hours < 0:
                raise ValidationError(f"Row {idx}: estimated hours must be a finite number >= 0.")

        row_parent = stack[level]
        if row_parent is not None and not row_parent.is_group:
            row_parent.is_group = True
            row_parent.save(update_fields=["is_group", "updated_at"])

        task = Task(
            project=project,
            parent=row_parent,
            title=title,
            assignee=assignee,
            due_date=due_date,
            expected_hours=hours,
        )
        try:
            task.full_clean()
        except ValidationError as exc:
            msg = "; ".join(exc.messages)
            raise ValidationError(f"Row {idx}: {msg}") from None

        task.save()
        created.append(task)
        stack = stack[: level + 1] + [task]

    return created


def log_time(task: Task, user, hours, note: str = "", date=None) -> TimeLog:
    """Record hours on a task and add them to Task.actual_hours (which every roll-up already sums)."""
    hours = Decimal(str(hours))
    if hours <= 0 or hours > 24:
        raise ValidationError("Log between 0.05 and 24 hours.")
    with transaction.atomic():
        entry = TimeLog.objects.create(task=task, user=user, hours=hours, note=note[:255], date=date or timezone.localdate())
        Task.objects.filter(pk=task.pk).update(actual_hours=F("actual_hours") + hours)
    return entry


def delete_time_log(entry: TimeLog) -> None:
    with transaction.atomic():
        Task.objects.filter(pk=entry.task_id).update(actual_hours=Greatest(F("actual_hours") - entry.hours, Decimal("0")))
        entry.delete()


def board_columns(project: Project) -> list[dict]:
    """Kanban columns: every non-group task, grouped by status in Status order."""
    tasks = list(project.tasks.filter(is_group=False).select_related("assignee", "milestone").order_by(
        F("due_date").asc(nulls_last=True), "pk"))
    return [{"status": value, "label": label, "tasks": [t for t in tasks if t.status == value]}
            for value, label in Task.Status.choices]


def notify_project_delays() -> int:
    """Tell each open project's owner (once per run) that it is at risk or delayed. Returns notifications sent."""
    from core.notifications import notify

    sent = 0
    for project in Project.objects.filter(status=Project.Status.ACTIVE, owner__isnull=False).select_related("owner", "customer"):
        health = project.health
        if health not in ("at_risk", "delayed"):
            continue
        late = project.tasks.filter(is_group=False, due_date__lt=timezone.localdate()).exclude(
            status__in=[Task.Status.DONE, Task.Status.CANCELLED]).count()
        notify(project.owner, f"{project.name} is {'delayed' if health == 'delayed' else 'at risk'}",
               body=f"{late} late task(s)." + (f" Customer: {project.customer.name}." if project.customer_id else ""),
               url=f"/pms/{project.pk}/", category="pms", level="warning")
        sent += 1
    return sent
