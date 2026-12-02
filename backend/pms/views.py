"""PMS views (/pms/). Roles from meta_connector.roles: Viewer reads, Agent creates/edits, Admin sees all."""

from decimal import Decimal
import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, F, Q, RestrictedError, Sum
from django.db.models.functions import Coalesce
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.generic import CreateView, DetailView, ListView

from core.roles import ADMIN, AGENT, RoleRequiredMixin, get_role, has_role
from core.safety import ActionsMixin, int_or
from pms import services
from pms.forms import ProjectForm, TaskForm
from pms.models import Milestone, Project, Task

PAGE_SIZE = 25


class PMSView(RoleRequiredMixin):
    """Role check + shared template context for PMS."""

    def get_context_data(self, **kwargs):
        user = self.request.user
        return super().get_context_data(
            pms_role=get_role(user),
            can_edit=has_role(user, AGENT),
            is_admin=has_role(user, ADMIN),
            today=timezone.localdate(),
            **kwargs,
        )


def compute_builder_slots(rows: list[dict]) -> dict[str, dict[str, int]]:
    """Compute CSS flex order & indent for the inline bulk tree builder under every task and at top level."""
    slots: dict[str, dict[str, int]] = {"": {"order": 2 * len(rows) + 1, "indent": 0}}
    for i, row in enumerate(rows):
        depth = row["depth"]
        end = i
        j = i + 1
        while j < len(rows) and rows[j]["depth"] > depth:
            end = j
            j += 1
        slots[str(row["task"].pk)] = {"order": 2 * end + 3, "indent": (depth + 1) * 24}
    return slots


class ProjectListView(PMSView, ListView):
    template_name = "pms/project_list.html"
    context_object_name = "projects"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        qs = (
            Project.objects.visible_to(self.request.user)
            .select_related("owner")
            .annotate(
                total_tasks=Count("tasks", distinct=True),
                done_tasks=Count("tasks", filter=Q(tasks__status=Task.Status.DONE), distinct=True),
                total_expected_hours=Coalesce(Sum("tasks__expected_hours"), Decimal("0.00")),
                total_actual_hours=Coalesce(Sum("tasks__actual_hours"), Decimal("0.00")),
                late_tasks=Count("tasks", distinct=True, filter=Q(
                    tasks__due_date__lt=timezone.localdate(), tasks__is_group=False) & ~Q(
                    tasks__status__in=[Task.Status.DONE, Task.Status.CANCELLED])),
                late_milestones=Count("milestones", distinct=True, filter=Q(
                    milestones__done=False, milestones__due_date__lt=timezone.localdate())),
            )
            .order_by("-created_at")  # annotate() drops Meta.ordering; pagination needs one
        )
        q = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "").strip()
        if q:
            qs = qs.filter(name__icontains=q)
        if status in Project.Status.values:
            qs = qs.filter(status=status)
        return qs

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            status_filter=self.request.GET.get("status", "").strip(),
            status_choices=Project.Status.choices,
            **kwargs,
        )


class ProjectCreateView(PMSView, CreateView):
    role = AGENT
    form_class = ProjectForm
    template_name = "pms/project_form.html"
    extra_context = {"title": "New project"}

    def form_valid(self, form):
        form.instance.owner = self.request.user
        project = form.save()
        messages.success(self.request, f"Project \"{project.name}\" created.")
        return redirect("pms:project", project.pk)

    def get_context_data(self, **kwargs):
        return super().get_context_data(back=reverse("pms:projects"), **kwargs)


class ProjectDetailView(PMSView, ActionsMixin, DetailView):
    template_name = "pms/project_detail.html"
    context_object_name = "project"

    def get_queryset(self):
        return Project.objects.visible_to(self.request.user).select_related("owner", "customer", "opportunity").prefetch_related("members")

    def get_context_data(self, **kwargs):
        project = self.object
        rows = project.task_rows()
        for idx, r in enumerate(rows):
            r["order"] = 2 * idx + 2

        total_tasks = len(rows)
        # same rule as each row's roll-up: only leaf, non-cancelled tasks count
        leaves = [r["task"] for r in rows if not r["child_count"] and r["task"].status != Task.Status.CANCELLED]
        leaf_tasks = len(leaves)
        done_tasks = sum(1 for t in leaves if t.status == Task.Status.DONE)
        project_progress = round((done_tasks / leaf_tasks) * 100) if leaf_tasks else 0
        total_expected_hours = sum((r["task"].expected_hours or Decimal("0.00") for r in rows), Decimal("0.00"))
        total_actual_hours = sum((r["task"].actual_hours or Decimal("0.00") for r in rows), Decimal("0.00"))

        slots = compute_builder_slots(rows)
        group_ids = [r["task"].pk for r in rows if r["task"].is_group or r["child_count"] > 0]
        parent_options = [{"id": str(r["task"].pk), "label": ("— " * r["depth"]) + r["task"].title} for r in rows]
        User = get_user_model()
        users = [
            {"id": str(u.pk), "name": u.get_full_name() or u.get_username()}
            for u in User.objects.filter(is_active=True).order_by("username")
        ]

        kwargs.setdefault("form", ProjectForm(instance=project))
        kwargs.setdefault("bulk_draft", {"rows": [], "anchor": ""})

        return super().get_context_data(
            rows=rows,
            slots=slots,
            group_ids=group_ids,
            parent_options=parent_options,
            users=users,
            total_tasks=total_tasks,
            leaf_tasks=leaf_tasks,
            done_tasks=done_tasks,
            project_progress=project_progress,
            total_expected_hours=total_expected_hours,
            total_actual_hours=total_actual_hours,
            can_delete=has_role(self.request.user, ADMIN) or project.owner_id == self.request.user.pk,
            milestones=project.milestones.annotate(
                task_count=Count("tasks"), done_count=Count("tasks", filter=Q(tasks__status=Task.Status.DONE))),
            late_tasks=[t for t in leaves if t.is_late],
            progress_label=f"{project_progress}%",
            progress_hint=f"{done_tasks} of {leaf_tasks} tasks done",
            hours_hint=f"of {total_expected_hours:.1f} estimated",
            status_chart={"type": "doughnut", "labels": [label for _, label in Task.Status.choices],
                          "datasets": [{"label": "Tasks", "data": [sum(1 for t in leaves if t.status == v) for v, _ in Task.Status.choices]}]}
            if leaves else {},
            **kwargs,
        )

    def post_milestone_add(self):
        title = self.request.POST.get("title", "").strip()[:200]
        if not title:
            messages.error(self.request, "Give the milestone a name.")
        else:
            Milestone.objects.create(project=self.object, title=title,
                                     due_date=self.request.POST.get("due_date") or None)
            messages.success(self.request, f"Milestone \"{title}\" added.")
        return redirect(reverse("pms:project", args=[self.object.pk]) + "#milestones")

    def _milestone(self):
        return get_object_or_404(Milestone, project=self.object, pk=int_or(self.request.POST.get("milestone_id")))

    def post_milestone_toggle(self):
        m = self._milestone()
        m.done = not m.done
        m.save(update_fields=["done", "updated_at"])
        return redirect(reverse("pms:project", args=[self.object.pk]) + "#milestones")

    def post_milestone_delete(self):
        m = self._milestone()
        m.delete()
        messages.success(self.request, f"Milestone \"{m.title}\" deleted. Its tasks are kept.")
        return redirect(reverse("pms:project", args=[self.object.pk]) + "#milestones")

    def post_update(self):
        form = ProjectForm(self.request.POST, instance=self.object)
        if not form.is_valid():
            return self.rerender(form=form)
        form.save()
        messages.success(self.request, "Project updated.")
        return redirect("pms:project", self.object.pk)

    def post_bulk(self):
        raw_tree = self.request.POST.get("tree", "")
        anchor = self.request.POST.get("parent", "").strip()
        parent = None
        if anchor:
            anchor_id = int_or(anchor, 0)
            parent = Task.objects.filter(project=self.object, pk=anchor_id).first() if anchor_id else None
            if parent is None:
                return self.rerender(
                    bulk_error="Selected parent task was not found in this project.",
                    bulk_draft={"rows": [], "anchor": ""},
                )
        try:
            rows = json.loads(raw_tree or "[]")
        except (ValueError, TypeError):
            return self.rerender(
                bulk_error="Invalid task outline data. Please check your rows and try again.",
                bulk_draft={"rows": [], "anchor": anchor},
            )

        try:
            created = services.create_tree(self.object, parent, rows)
        except ValidationError as exc:
            msg = "; ".join(exc.messages)
            return self.rerender(
                bulk_error=msg,
                bulk_draft={"rows": rows if isinstance(rows, list) else [], "anchor": anchor},
            )

        messages.success(self.request, f"{len(created)} task{'s' if len(created) != 1 else ''} created.")
        return redirect(reverse("pms:project", args=[self.object.pk]) + f"#task-{created[0].pk}")

    def post_delete(self):
        if not (has_role(self.request.user, ADMIN) or self.object.owner_id == self.request.user.pk):
            raise PermissionDenied("Only an Admin or the project owner can delete this project.")
        name = self.object.name
        self.object.delete()
        messages.success(self.request, f"Project \"{name}\" deleted.")
        return redirect("pms:projects")


class ProjectBoardView(PMSView, ActionsMixin, DetailView):
    """Kanban board: drag a card to another column to change its status."""

    template_name = "pms/project_board.html"
    context_object_name = "project"

    def get_queryset(self):
        return Project.objects.visible_to(self.request.user)

    def get_context_data(self, **kwargs):
        return super().get_context_data(columns=services.board_columns(self.object), **kwargs)

    def post_move(self):
        task = get_object_or_404(Task, project=self.object, is_group=False, pk=int_or(self.request.POST.get("task_id")))
        status = self.request.POST.get("status", "")
        if status not in Task.Status.values:
            return HttpResponseBadRequest("Invalid status")
        task.status = status
        task.save(update_fields=["status", "updated_at"])
        blockers = list(task.open_blockers().values_list("title", flat=True)) if status in (Task.Status.WORKING, Task.Status.DONE) else []
        if self.request.headers.get("Accept", "").startswith("application/json"):
            return JsonResponse({"ok": True, "status": status, "blocked_by": blockers})
        return redirect("pms:project-board", self.object.pk)


class TaskCreateView(PMSView, CreateView):
    role = AGENT
    form_class = TaskForm
    template_name = "pms/task_form.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and has_role(request.user, AGENT):
            self.project = get_object_or_404(Project.objects.visible_to(request.user), pk=kwargs["pk"])
        else:
            self.project = None
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kw = super().get_form_kwargs()
        kw["project"] = self.project
        return kw

    def get_initial(self):
        initial = {"assignee": self.request.user}
        if parent_id := self.request.GET.get("parent"):
            parent = Task.objects.filter(project=self.project, pk=parent_id, is_group=True).first()
            if parent:
                initial["parent"] = parent
        return initial

    def form_valid(self, form):
        task = form.save()
        messages.success(self.request, f"Task \"{task.title}\" created.")
        if "add_another" in self.request.POST:
            url = reverse("pms:task-create", args=[self.project.pk])
            if task.parent_id:
                url += f"?parent={task.parent_id}"
            return redirect(url)
        return redirect(reverse("pms:project", args=[self.project.pk]) + f"#task-{task.pk}")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            project=self.project,
            title=f"New task · {self.project.name}",
            back=reverse("pms:project", args=[self.project.pk]),
            **kwargs,
        )


class TaskDetailView(PMSView, ActionsMixin, DetailView):
    template_name = "pms/task_detail.html"
    context_object_name = "task"

    def get_queryset(self):
        visible_projects = Project.objects.visible_to(self.request.user)
        return Task.objects.filter(project__in=visible_projects).select_related("project", "parent", "assignee")

    def get_context_data(self, **kwargs):
        task = self.object
        ancestor_pks = task.ancestor_ids()
        ancestors_map = Task.objects.in_bulk(ancestor_pks)
        ancestors = [ancestors_map[pk] for pk in ancestor_pks if pk in ancestors_map]
        subtasks = list(task.children.select_related("assignee").order_by("created_at", "pk"))
        kwargs.setdefault("form", TaskForm(project=task.project, instance=task))
        return super().get_context_data(
            project=task.project,
            ancestors=ancestors,
            subtasks=subtasks,
            has_children=bool(subtasks),
            can_delete=self.can_delete(),
            status_choices=Task.Status.choices,
            time_logs=task.time_logs.select_related("user")[:20],
            open_blockers=task.open_blockers(),
            blocks=task.blocks.exclude(status__in=[Task.Status.DONE, Task.Status.CANCELLED]),
            **kwargs,
        )

    def post_log_time(self):
        try:
            services.log_time(self.object, self.request.user, self.request.POST.get("hours", "0") or "0",
                              note=self.request.POST.get("note", "").strip(), date=self.request.POST.get("date") or None)
            messages.success(self.request, "Time logged.")
        except (ValidationError, ArithmeticError, ValueError):
            messages.error(self.request, "Log between 0.05 and 24 hours.")
        return redirect(reverse("pms:task", args=[self.object.pk]) + "#time")

    def post_delete_log(self):
        entry = get_object_or_404(self.object.time_logs, pk=int_or(self.request.POST.get("log_id")))
        if entry.user_id != self.request.user.pk and not self.can_delete():
            raise PermissionDenied("You can only remove your own time entries.")
        services.delete_time_log(entry)
        messages.success(self.request, "Time entry removed.")
        return redirect(reverse("pms:task", args=[self.object.pk]) + "#time")

    def post_update(self):
        form = TaskForm(self.request.POST, project=self.object.project, instance=self.object)
        if not form.is_valid():
            return self.rerender(form=form)
        form.save()
        messages.success(self.request, "Task updated.")
        return redirect("pms:task", self.object.pk)

    def post_status(self):
        new_status = self.request.POST.get("status", "").strip()
        if new_status not in Task.Status.values:
            return HttpResponseBadRequest("Invalid status")
        self.object.status = new_status
        self.object.save(update_fields=["status", "updated_at"])
        messages.success(self.request, f"Status set to {self.object.get_status_display()}.")
        if new_status in (Task.Status.WORKING, Task.Status.DONE) and (blockers := list(self.object.open_blockers()[:3])):
            messages.warning(self.request, "Heads up: still waiting on " + ", ".join(t.title for t in blockers) + ".")
        return redirect("pms:task", self.object.pk)

    def can_delete(self) -> bool:
        """Same rule as deleting the project: an Admin or the project owner (Agents cannot delete)."""
        return has_role(self.request.user, ADMIN) or self.object.project.owner_id == self.request.user.pk

    def post_delete(self):
        if not self.can_delete():
            raise PermissionDenied("Only an Admin or the project owner can delete tasks.")
        project_pk = self.object.project_id
        try:
            self.object.delete()
        except RestrictedError:
            messages.error(self.request, "Cannot delete a task that has subtasks. Delete or move subtasks first.")
            return redirect("pms:task", self.object.pk)
        messages.success(self.request, "Task deleted.")
        return redirect("pms:project", project_pk)


class MyTasksView(PMSView, ListView):
    template_name = "pms/my_tasks.html"
    context_object_name = "tasks"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        visible_projects = Project.objects.visible_to(self.request.user)
        return (
            Task.objects.filter(project__in=visible_projects, assignee=self.request.user)
            .exclude(status__in=[Task.Status.DONE, Task.Status.CANCELLED])
            .select_related("project", "parent")
            .order_by(F("due_date").asc(nulls_last=True), "created_at", "pk")
        )
