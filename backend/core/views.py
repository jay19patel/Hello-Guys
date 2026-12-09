import json
from datetime import datetime, time, timedelta
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView

from config.views import HubPortalView  # noqa: F401  (the single hub view, mounted at / by core.urls)
from core import audit, briefs as core_briefs, follow_ups as global_followups, jobs as core_jobs, notifications as global_notifications
from core.mixins import csv_response
from core.models import AuditLog, Brief, BriefCategory, FollowUp, FollowUpChannel, GlobalNotification, JobRunLog
from core.roles import ADMIN, AGENT, ROLE_HELP, ROLES, VIEWER, RoleRequiredMixin, get_role, has_role, set_role, team
from core.safety import int_or, json_body, redirect_next, safe_url
from hello_guy_ai.conf import ai_settings


def _wants_json(request) -> bool:
    return request.content_type == "application/json" or request.headers.get("Accept") == "application/json"


class _JsonLoginRequiredMixin:
    """Return 401 JSON instead of HTML redirect when an API call is unauthenticated."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Authentication required."}, status=401)
        return super().dispatch(request, *args, **kwargs)


class NotificationListView(_JsonLoginRequiredMixin, View):
    http_method_names = ["get"]

    def get(self, request):
        global_followups.notify_due_follow_ups(request.user)
        unread_only = request.GET.get("unread_only") in ("1", "true", "yes")
        category = request.GET.get("category") or None
        limit = int_or(request.GET.get("limit"), 30)
        rows = global_notifications.notifications_for(
            request.user, unread_only=unread_only, category=category, limit=limit
        )
        items = [
            {
                "id": n.pk,
                "title": n.title,
                "body": n.body,
                "url": safe_url(n.url),
                "category": n.category,
                "level": n.level,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ]
        now = timezone.now()
        fu_qs = FollowUp.objects.select_related("channel").filter(
            status=FollowUp.Status.PENDING
        ).filter(
            Q(assigned_to=request.user) | Q(assigned_to__isnull=True, created_by=request.user)
        ).order_by("due_at")
        followups = [
            {
                "id": fu.pk,
                "title": fu.title,
                "note": fu.note,
                "channel": fu.channel.name if fu.channel else "General",
                "channel_icon": fu.channel.icon if fu.channel else "fa-solid fa-bolt",
                "priority": fu.priority,
                "due_at": fu.due_at.isoformat(),
                "is_overdue": fu.due_at < now,
                "related_label": fu.related_label,
                "related_url": safe_url(fu.related_url, "/follow-ups/"),
            }
            for fu in fu_qs[:12]
        ]
        fu_agg = fu_qs.aggregate(
            total=Count("id"),
            due=Count("id", filter=Q(due_at__lte=now)),
        )
        return JsonResponse({
            "items": items,
            "unread_count": global_notifications.unread_count(request.user),
            "followups": followups,
            "followups_count": fu_agg["total"] or 0,
            "followups_due_count": fu_agg["due"] or 0,
        })


class NotificationUnreadCountView(_JsonLoginRequiredMixin, View):
    http_method_names = ["get"]

    def get(self, request):
        if cache.add(f"core:fu_poll:{request.user.pk}", 1, timeout=15):
            global_followups.notify_due_follow_ups(request.user)
        now = timezone.now()
        fu_agg = FollowUp.objects.filter(
            status=FollowUp.Status.PENDING
        ).filter(
            Q(assigned_to=request.user) | Q(assigned_to__isnull=True, created_by=request.user)
        ).aggregate(
            total=Count("id"),
            due=Count("id", filter=Q(due_at__lte=now)),
        )
        return JsonResponse({
            "count": global_notifications.unread_count(request.user),
            "followups_count": fu_agg["total"] or 0,
            "followups_due": fu_agg["due"] or 0,
        })


class NotificationMarkReadView(_JsonLoginRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request):
        import json as _json

        raw_body = request.body.decode("utf-8") if request.body else "{}"
        try:
            payload = _json.loads(raw_body or "{}")
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON body."}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"error": "Expected a JSON object."}, status=400)
        ids = payload.get("ids")
        if ids is not None and not (isinstance(ids, list) and all(type(i) is int for i in ids)):
            return JsonResponse({"error": "ids must be a list of integers."}, status=400)
        updated = global_notifications.mark_read(request.user, ids=ids)
        return JsonResponse({
            "count": updated,
            "unread_count": global_notifications.unread_count(request.user),
        })


def _parse_due_at(due_raw: str):
    dt = timezone.datetime.fromisoformat((due_raw or "").strip())
    return timezone.make_aware(dt, timezone.get_current_timezone()) if timezone.is_naive(dt) else dt


class CoreViewMixin(RoleRequiredMixin):
    """Shared context for Core workspace pages (role, overdue badge, unread badge, failed jobs badge)."""

    role = VIEWER
    edit_role = AGENT

    def get_context_data(self, **kwargs):
        user = self.request.user
        now = timezone.now()
        overdue_count = global_followups.visible_followups(user).filter(
            status=FollowUp.Status.PENDING, due_at__lt=now
        ).count()
        failed_jobs = JobRunLog.objects.filter(
            status=JobRunLog.Status.FAILED,
            started_at__gte=now - timedelta(hours=24),
        ).count()
        new_briefs = Brief.objects.filter(status=Brief.Status.NEW).count()
        return super().get_context_data(
            core_role=get_role(user),
            can_edit=has_role(user, AGENT),
            is_admin=has_role(user, ADMIN),
            core_overdue_count=overdue_count,
            core_unread_count=global_notifications.unread_count(user),
            core_failed_jobs=failed_jobs,
            core_new_briefs_count=new_briefs,
            **kwargs,
        )


class CoreOverviewView(CoreViewMixin, TemplateView):
    """Core workspace overview: follow-ups, notifications, jobs/schedulers, team & Google status."""

    template_name = "core/overview.html"

    def get_context_data(self, **kwargs):
        from google_workspace.models import GoogleAccount
        from hello_guy_ai.models import Trigger

        global_followups.ensure_default_channels()
        global_followups.notify_due_follow_ups(self.request.user)
        analytics = global_followups.followup_analytics(self.request.user)
        recent_followups = (
            global_followups.visible_followups(self.request.user)
            .select_related("channel", "customer")
            .filter(status=FollowUp.Status.PENDING)
            .order_by("due_at")[:6]
        )
        recent_notifications = global_notifications.notifications_for(self.request.user, limit=6)
        queues_info = core_jobs.inspect_queues()
        schedulers_count = 6 + Trigger.objects.filter(event=Trigger.Event.SCHEDULED).count()
        return super().get_context_data(
            fu_stats=analytics["stats"],
            total_notifications=GlobalNotification.objects.filter(user=self.request.user).count(),
            channels_count=FollowUpChannel.objects.filter(is_active=True).count(),
            recent_followups=recent_followups,
            recent_notifications=recent_notifications,
            recent_jobs=JobRunLog.objects.order_by("-started_at")[:6],
            recent_briefs=Brief.objects.select_related("category").exclude(status=Brief.Status.ARCHIVED)[:5],
            queues_info=queues_info,
            schedulers_count=schedulers_count,
            google_account=GoogleAccount.get_solo(),
            **kwargs,
        )


class NotificationPageView(CoreViewMixin, ListView):
    """Full-page list of global notifications for the current user."""

    template_name = "core/notifications.html"
    context_object_name = "notifications_list"
    paginate_by = 25
    edit_role = VIEWER

    def get_queryset(self):
        global_followups.notify_due_follow_ups(self.request.user)
        qs = GlobalNotification.objects.filter(user=self.request.user).order_by("-created_at")
        state = self.request.GET.get("state", "all").strip()
        category = self.request.GET.get("category", "").strip()
        q = self.request.GET.get("q", "").strip()
        if state == "unread":
            qs = qs.filter(is_read=False)
        elif state == "read":
            qs = qs.filter(is_read=True)
        if category:
            qs = qs.filter(category=category)
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(body__icontains=q) | Q(category__icontains=q))
        return qs

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "csv":
            rows = (
                [n.title, n.body, n.category, n.get_level_display(), "Read" if n.is_read else "Unread", n.created_at.isoformat()]
                for n in self.get_queryset()[:2000].iterator(chunk_size=250)
            )
            return csv_response("notifications.csv", ["Title", "Body", "Category", "Level", "Status", "Created At"], rows)
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action", "")
        if action == "mark-read":
            nid = int_or(request.POST.get("id"), 0)
            if nid:
                global_notifications.mark_read(request.user, ids=[nid])
                messages.success(request, "Notification marked as read.")
        elif action == "mark-all-read":
            updated = global_notifications.mark_read(request.user)
            messages.success(request, f"Marked {updated} notification(s) as read.")
        return redirect_next(request, "core:notifications-page")

    def get_context_data(self, **kwargs):
        categories = (
            GlobalNotification.objects.filter(user=self.request.user)
            .values_list("category", flat=True)
            .distinct()
            .order_by("category")
        )
        return super().get_context_data(
            state_filter=self.request.GET.get("state", "all").strip(),
            category_filter=self.request.GET.get("category", "").strip(),
            q=self.request.GET.get("q", "").strip(),
            categories=categories,
            **kwargs,
        )


class FollowUpChannelListView(CoreViewMixin, ListView):
    """Manage follow-up channels (WhatsApp, Call, Email, Payment, Custom)."""

    template_name = "core/channels.html"
    context_object_name = "channels_list"
    paginate_by = 25

    def get_queryset(self):
        global_followups.ensure_default_channels()
        qs = FollowUpChannel.objects.annotate(usage_count=Count("follow_ups")).order_by("name")
        q = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q))
        if status == "active":
            qs = qs.filter(is_active=True)
        elif status == "inactive":
            qs = qs.filter(is_active=False)
        return qs

    def post(self, request, *args, **kwargs):
        if not has_role(request.user, AGENT):
            raise PermissionDenied("This needs the Agent role.")
        action = request.POST.get("action", "")
        if action == "create":
            name = (request.POST.get("name") or "").strip()
            icon = (request.POST.get("icon") or "fa-solid fa-bolt").strip()
            color = (request.POST.get("color") or "indigo").strip()
            if not name:
                messages.error(request, "Channel name is required.")
            else:
                ch = global_followups.get_or_create_channel(name, icon=icon, color=color, user=request.user)
                messages.success(request, f"Channel \"{ch.name}\" ready.")
        elif action == "toggle":
            ch = get_object_or_404(FollowUpChannel, pk=int_or(request.POST.get("id"), 0))
            ch.is_active = not ch.is_active
            ch.save(update_fields=["is_active"])
            messages.success(request, f"Channel \"{ch.name}\" {'activated' if ch.is_active else 'deactivated'}.")
        return redirect("core:channels")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            status_filter=self.request.GET.get("status", "").strip(),
            **kwargs,
        )


def _todo_fields(data) -> dict:
    """To-do options shared by the create and edit forms (kind, reminder lead time, repeat)."""
    out = {"remind_before_minutes": max(0, min(int_or(data.get("remind_before_minutes"), 0), global_followups.MAX_REMIND_MINUTES))}
    if data.get("kind") in FollowUp.Kind.values:
        out["kind"] = data["kind"]
    if data.get("recurrence", "") in FollowUp.Recurrence.values:
        out["recurrence"] = data.get("recurrence", "")
    return out


class FollowUpListView(CoreViewMixin, ListView):
    """Unified Follow-ups hub: CRM leads, meetings, payments, and general tasks."""

    template_name = "core/follow_ups.html"
    context_object_name = "follow_ups"
    paginate_by = 25
    role = VIEWER

    def get_queryset(self):
        from crm.models import Customer

        global_followups.ensure_default_channels()
        status = self.request.GET.get("status", FollowUp.Status.PENDING)
        channel_slug = self.request.GET.get("channel", "").strip()
        priority = self.request.GET.get("priority", "").strip()
        customer_id = int_or(self.request.GET.get("customer"))
        q = self.request.GET.get("q", "").strip()
        now = timezone.now()
        tz = timezone.get_current_timezone()
        today_date = timezone.localdate(now)
        today_start = datetime.combine(today_date, time.min, tzinfo=tz)
        today_end = today_start + timedelta(days=1)

        qs = global_followups.visible_followups(self.request.user).select_related(
            "channel", "assigned_to", "created_by", "customer", "opportunity"
        )
        if status == "overdue":
            qs = qs.filter(status=FollowUp.Status.PENDING, due_at__lt=now)
        elif status == "today":
            qs = qs.filter(status=FollowUp.Status.PENDING, due_at__gte=today_start, due_at__lt=today_end)
        elif status in FollowUp.Status.values:
            qs = qs.filter(status=status)

        if channel_slug:
            qs = qs.filter(channel__slug=channel_slug)
        if priority in FollowUp.Priority.values:
            qs = qs.filter(priority=priority)
        if customer_id:
            qs = qs.filter(customer_id=customer_id)
        if self.request.GET.get("mine"):
            qs = qs.filter(assigned_to=self.request.user)
        if q:
            qs = qs.filter(
                Q(title__icontains=q) | Q(note__icontains=q) | Q(related_label__icontains=q) | Q(customer__name__icontains=q)
            )
        self._customers = Customer.objects.only("id", "name", "company").order_by("name")[:100]
        return qs.order_by("due_at" if status in ("pending", "overdue", "today") else "-updated_at")

    def get_context_data(self, **kwargs):
        default_due = (timezone.now() + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
        analytics = global_followups.followup_analytics(self.request.user)
        return super().get_context_data(
            status_filter=self.request.GET.get("status", FollowUp.Status.PENDING),
            channel_filter=self.request.GET.get("channel", "").strip(),
            priority_filter=self.request.GET.get("priority", "").strip(),
            mine_filter=bool(self.request.GET.get("mine")),
            q=self.request.GET.get("q", "").strip(),
            channels=FollowUpChannel.objects.filter(is_active=True),
            priorities=FollowUp.Priority.choices,
            customers=getattr(self, "_customers", []),
            team_users=team().order_by("username"),
            kinds=FollowUp.Kind.choices,
            recurrences=FollowUp.Recurrence.choices,
            remind_options=global_followups.REMIND_OPTIONS,
            trend_chart={"type": "line", "labels": analytics["daily_trend"]["labels"], "datasets": [
                {"label": "Scheduled", "data": analytics["daily_trend"]["scheduled"]},
                {"label": "Completed", "data": analytics["daily_trend"]["completed"], "color": "ok"},
            ]},
            default_due=timezone.localtime(default_due).strftime("%Y-%m-%dT%H:%M"),
            **analytics,
            **kwargs,
        )


class TodayView(CoreViewMixin, TemplateView):
    """My Day: overdue + today's to-dos by hour, my PMS tasks and meetings, quick add, and a 14-day chart."""

    template_name = "core/today.html"

    def get_context_data(self, **kwargs):
        from crm.models import Meeting
        from pms.models import Task

        user = self.request.user
        now = timezone.now()
        tz = timezone.get_current_timezone()
        day_start = datetime.combine(timezone.localdate(now), time.min, tzinfo=tz)
        day_end = day_start + timedelta(days=1)
        mine = FollowUp.objects.filter(Q(assigned_to=user) | Q(assigned_to__isnull=True, created_by=user)).select_related(
            "channel", "customer", "opportunity")
        pending = mine.filter(status=FollowUp.Status.PENDING)
        open_tasks = Task.objects.filter(assignee=user, is_group=False).exclude(
            status__in=[Task.Status.DONE, Task.Status.CANCELLED]).select_related("project")
        trend = global_followups.followup_analytics(user)["daily_trend"]
        return super().get_context_data(
            overdue=list(pending.filter(due_at__lt=day_start).order_by("due_at")[:20]),
            today_items=list(pending.filter(due_at__gte=day_start, due_at__lt=day_end).order_by("due_at")),
            upcoming=list(pending.filter(due_at__gte=day_end, due_at__lt=day_end + timedelta(days=7)).order_by("due_at")[:10]),
            done_today=mine.filter(status=FollowUp.Status.DONE, completed_at__gte=day_start).count(),
            tasks_due=list(open_tasks.filter(due_date__lte=timezone.localdate(now)).order_by("due_date", "-priority")[:15]),
            meetings=list(Meeting.objects.filter(start_at__gte=day_start, start_at__lt=day_end).exclude(
                status=Meeting.Status.CANCELLED).filter(Q(organizer=user) | Q(organizer__isnull=True)).select_related("customer").order_by("start_at")),
            trend_chart={"type": "bar", "labels": trend["labels"], "datasets": [
                {"label": "Scheduled", "data": trend["scheduled"], "color": "muted"},
                {"label": "Completed", "data": trend["completed"], "color": "ok"},
            ]},
            kinds=FollowUp.Kind.choices,
            recurrences=FollowUp.Recurrence.choices,
            remind_options=global_followups.REMIND_OPTIONS,
            now=now,
            today=timezone.localdate(now),
            **kwargs,
        )


class QuickTodoView(RoleRequiredMixin, View):
    """One-line add from My Day: "call Rahul tomorrow 3pm" or "kal 3 baje invoice bhejna"."""

    http_method_names = ["post"]
    role = edit_role = AGENT

    def post(self, request):
        text = request.POST.get("text", "").strip()[:500]
        if not text:
            messages.error(request, "Type what you need to do.")
            return redirect_next(request, "core:today")
        parsed = global_followups.parse_quick_todo(text)
        fu = global_followups.schedule_follow_up(
            title=parsed["title"], due_at=parsed["due_at"], kind=parsed["kind"],
            assigned_to=request.user, created_by=request.user, notify_now=False,
        )
        when = timezone.localtime(fu.due_at).strftime("%a %d %b, %I:%M %p")
        messages.success(request, f"Added \"{fu.title}\" for {when}.")
        return redirect_next(request, "core:today")


class FollowUpCreateView(RoleRequiredMixin, View):
    http_method_names = ["post"]
    role = edit_role = AGENT

    def post(self, request):
        customer_raw = request.POST.get("customer_id")
        customer = opportunity = None
        if customer_raw:
            from crm.models import Customer, Opportunity

            customer = get_object_or_404(Customer, pk=int_or(customer_raw, 0))
            opp_id = int_or(request.POST.get("opportunity_id"), 0)
            opportunity = Opportunity.objects.filter(pk=opp_id, customer=customer).first() if opp_id else None

        title = request.POST.get("title", "").strip()
        if customer is None and not title:
            messages.error(request, "Give your follow-up a title.")
            return redirect_next(request, "core:follow-ups")

        try:
            due_at = _parse_due_at(request.POST.get("due_at", ""))
        except ValueError:
            messages.error(request, "Pick a valid due date and time.")
            return redirect_next(request, "core:follow-ups")

        new_channel_name = request.POST.get("new_channel_name", "").strip()
        if new_channel_name:
            channel = global_followups.get_or_create_channel(
                new_channel_name,
                icon=request.POST.get("new_channel_icon", "fa-solid fa-bolt").strip(),
                color=request.POST.get("new_channel_color", "indigo").strip(),
                user=request.user,
            )
        else:
            channel = request.POST.get("channel") or None

        priority = request.POST.get("priority", FollowUp.Priority.NORMAL)
        note = request.POST.get("note", "").strip()
        todo_fields = _todo_fields(request.POST)
        assigned_id = int_or(request.POST.get("assigned_to"))
        assigned_to = (team().filter(pk=assigned_id).first() if assigned_id else None) or (None if customer else request.user)

        if customer is not None:
            from crm import services as crm_services

            crm_services.schedule_follow_up(
                customer=customer,
                opportunity=opportunity,
                due_at=due_at,
                channel=(channel.name if hasattr(channel, "name") else (channel or "WhatsApp")),
                note=note,
                title=title,
                priority=priority,
                assigned_to=assigned_to,
                created_by=request.user,
                **todo_fields,
            )
            messages.success(request, f"Follow-up scheduled for {customer.name}.")
        else:
            global_followups.schedule_follow_up(
                title=title,
                due_at=due_at,
                channel=channel,
                note=note,
                priority=priority,
                assigned_to=assigned_to,
                created_by=request.user,
                related_label=request.POST.get("related_label", "").strip(),
                related_url=request.POST.get("related_url", "").strip(),
                **todo_fields,
            )
            messages.success(request, f"\"{title}\" added to your To-Do.")
        return redirect_next(request, "core:follow-ups")


class FollowUpChannelCreateView(RoleRequiredMixin, View):
    http_method_names = ["post"]
    role = edit_role = AGENT

    def post(self, request):
        is_json = request.content_type == "application/json"
        data = json_body(request) if is_json else request.POST
        name = (data.get("name") or "").strip()
        icon = (data.get("icon") or "fa-solid fa-bolt").strip()
        color = (data.get("color") or "indigo").strip()

        if not name:
            if is_json:
                return JsonResponse({"error": "Channel name is required."}, status=400)
            messages.error(request, "Channel name is required.")
            return redirect("core:follow-ups")

        channel = global_followups.get_or_create_channel(name, icon=icon, color=color, user=request.user)
        if _wants_json(request):
            return JsonResponse({"id": channel.pk, "name": channel.name, "slug": channel.slug, "icon": channel.icon, "color": channel.color}, status=201)
        messages.success(request, f"Channel \"{channel.name}\" ready.")
        return redirect("core:follow-ups")


class FollowUpActionView(RoleRequiredMixin, View):
    http_method_names = ["post"]
    role = edit_role = AGENT

    def post(self, request, pk: int):
        fu = get_object_or_404(global_followups.visible_followups(request.user), pk=pk)
        data = json_body(request) if request.content_type == "application/json" else request.POST
        action = data.get("action", "")
        hours = int_or(data.get("hours"), 24)

        if action == "done":
            global_followups.complete_follow_up(fu, user=request.user)
            msg = "Follow-up marked done."
        elif action == "snooze":
            preset = (data.get("preset") or "").strip()
            custom_due = None
            tz = timezone.get_current_timezone()
            now_local = timezone.localtime(timezone.now(), tz)
            if preset == "tomorrow":
                custom_due = datetime.combine(now_local.date() + timedelta(days=1), time(10, 0), tzinfo=tz)
                msg = "Follow-up moved to tomorrow 10:00 AM."
            elif preset == "next_monday":
                days_ahead = (7 - now_local.weekday()) % 7 or 7
                custom_due = datetime.combine(now_local.date() + timedelta(days=days_ahead), time(10, 0), tzinfo=tz)
                msg = "Follow-up moved to next Monday 10:00 AM."
            elif data.get("due_at"):
                try:
                    custom_due = _parse_due_at(data.get("due_at", ""))
                    msg = "Follow-up rescheduled."
                except ValueError:
                    if _wants_json(request):
                        return JsonResponse({"error": "Invalid due_at datetime format."}, status=400)
                    messages.error(request, "Invalid due_at datetime format.")
                    return redirect_next(request, "core:follow-ups")
            else:
                msg = f"Follow-up snoozed +{max(1, min(hours, 24 * 30))}h."
            global_followups.snooze_follow_up(fu, hours=hours, due_at=custom_due)
        elif action == "cancel":
            global_followups.cancel_follow_up(fu)
            msg = "Follow-up cancelled."
        elif action == "delete":
            global_followups.delete_follow_up(fu)
            audit.log_event(request, action="followup.delete", target_label=fu.title)
            msg = f"\"{fu.title}\" deleted."
        elif action == "update":
            changes = {k: v for k, v in _todo_fields(data).items() if k != "source"}
            if title := (data.get("title") or "").strip()[:200]:
                changes["title"] = title
            changes["note"] = (data.get("note") or "").strip()[:2000]
            if data.get("priority") in FollowUp.Priority.values:
                changes["priority"] = data["priority"]
            if data.get("channel"):
                changes["channel"] = FollowUpChannel.objects.filter(pk=int_or(data.get("channel"))).first() or fu.channel
            if assignee := team().filter(pk=int_or(data.get("assigned_to"))).first():
                changes["assigned_to"] = assignee
            try:
                if data.get("due_at"):
                    changes["due_at"] = _parse_due_at(data["due_at"])
                global_followups.update_follow_up(fu, **changes)
            except (ValueError, ValidationError):
                if _wants_json(request):
                    return JsonResponse({"error": "Check the title and due date."}, status=400)
                messages.error(request, "Not saved. Check the title and due date.")
                return redirect_next(request, "core:follow-ups")
            msg = "Saved."
        else:
            if _wants_json(request):
                return JsonResponse({"error": "Unknown action"}, status=400)
            return redirect("core:follow-ups")

        if _wants_json(request):
            return JsonResponse({"ok": True, "status": fu.status, "due_at": fu.due_at.isoformat()})
        messages.success(request, msg)
        return redirect_next(request, "core:follow-ups")


class QuickSearchAPIView(RoleRequiredMixin, View):
    """Global Cmd/Ctrl+K command palette search across pages, CRM leads/customers, Follow-ups and Projects."""

    http_method_names = ["get"]
    role = VIEWER

    _PAGES = [
        {"title": "Hub Portal", "sub": "Module launcher & daily summary", "url": "/", "icon": "fa-solid fa-shapes"},
        {"title": "Core Overview", "sub": "Follow-ups, notifications & platform tools", "url": "/core/", "icon": "fa-solid fa-cubes"},
        {"title": "Briefs & Plans", "sub": "Meeting preps, customer briefs, daily plans & analyses", "url": "/core/briefs/", "icon": "fa-solid fa-file-lines"},
        {"title": "Brief Categories", "sub": "Customize categories for workspace briefs", "url": "/core/briefs/categories/", "icon": "fa-solid fa-folder-open"},
        {"title": "Follow-ups", "sub": "Scheduled callbacks, reminders & trends", "url": "/follow-ups/", "icon": "fa-regular fa-clock"},
        {"title": "Overdue Follow-ups", "sub": "Action overdue follow-ups now", "url": "/follow-ups/?status=overdue", "icon": "fa-solid fa-triangle-exclamation"},
        {"title": "Notifications", "sub": "All platform alerts & activity", "url": "/core/notifications/", "icon": "fa-regular fa-bell"},
        {"title": "Follow-up Channels", "sub": "Manage follow-up channels", "url": "/core/channels/", "icon": "fa-solid fa-bolt"},
        {"title": "Background Jobs", "sub": "Dramatiq queues, job logs & failures", "url": "/core/jobs/", "icon": "fa-solid fa-gears"},
        {"title": "Schedulers & Cron", "sub": "Periodic tasks & scheduled AI triggers", "url": "/core/schedulers/", "icon": "fa-solid fa-calendar-check"},
        {"title": "System Health", "sub": "DB, Redis, Worker, AI, Google & Meta health", "url": "/core/health/", "icon": "fa-solid fa-heart-pulse"},
        {"title": "Team & Roles", "sub": "Users & Admin/Agent/Viewer permissions", "url": "/core/users/", "icon": "fa-solid fa-users-gear"},
        {"title": "Audit Log", "sub": "Platform-wide security & change history", "url": "/core/audit/", "icon": "fa-solid fa-shield-halved"},
        {"title": "CRM Overview", "sub": "Pipeline KPIs, funnel & leaderboard", "url": "/crm/", "icon": "fa-solid fa-chart-simple"},
        {"title": "Opportunities Pipeline", "sub": "Kanban board & deal stages", "url": "/crm/opportunities/", "icon": "fa-solid fa-columns"},
        {"title": "Customers", "sub": "All contacts & accounts", "url": "/crm/customers/", "icon": "fa-solid fa-user-tie"},
        {"title": "CRM Emails", "sub": "Sent & received customer emails", "url": "/crm/emails/", "icon": "fa-solid fa-envelope"},
        {"title": "Meetings", "sub": "Calendar & transcripts", "url": "/crm/meetings/", "icon": "fa-solid fa-calendar-days"},
        {"title": "Website Chat", "sub": "Website visitors' chats (AI)", "url": "/ai/website-chat/", "icon": "fa-solid fa-globe"},
        {"title": "Channel Chats", "sub": "WhatsApp, Instagram & Telegram chats", "url": "/channels/chats/", "icon": "fa-solid fa-comments"},
        {"title": "Projects", "sub": "Internal PMS tasks & milestones", "url": "/pms/", "icon": "fa-solid fa-diagram-project"},
        {"title": "Channels", "sub": "WhatsApp, Instagram & Telegram: overview, contacts, logs", "url": "/channels/", "icon": "fa-solid fa-tower-broadcast"},
        {"title": "AI Approvals", "sub": "Review drafted AI replies on every channel", "url": "/channels/approvals/", "icon": "fa-solid fa-wand-magic-sparkles"},
        {"title": "AI Analytics", "sub": "LLM usage, health & runs", "url": "/ai/analytics/", "icon": "fa-solid fa-chart-line"},
        {"title": "AI Chat", "sub": "Talk to Hello Guy & Sales Assistant", "url": "/chat/", "icon": "fa-solid fa-robot"},
        {"title": "Google Workspace", "sub": "Calendar, Drive & Gmail sync", "url": "/google/", "icon": "fa-brands fa-google"},
        {"title": "Google Auth & OAuth", "sub": "Connect Google account & credentials", "url": "/google/auth/", "icon": "fa-solid fa-key"},
        {"title": "Gmail & Emails (Google)", "sub": "Synced Gmail messages in Google Workspace", "url": "/google/emails/", "icon": "fa-solid fa-envelope"},
        {"title": "Google Calendar Events", "sub": "Synced calendar events & Meet links", "url": "/google/calendar/", "icon": "fa-solid fa-calendar-days"},
        {"title": "Google Drive Files", "sub": "All synced customer Drive items", "url": "/google/files/", "icon": "fa-brands fa-google-drive"},
    ]

    def get(self, request):
        from crm.models import Customer, Opportunity
        from pms.models import Project

        q = request.GET.get("q", "").strip()[:80]
        ql = q.lower()
        results = []

        pages = [p for p in self._PAGES if not ql or ql in p["title"].lower() or ql in p["sub"].lower()]
        for p in pages[:6]:
            results.append({"group": "Navigate", **p})

        if len(q) >= 2:
            for c in Customer.objects.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(phone__icontains=q) | Q(company__icontains=q))[:5]:
                results.append({
                    "group": "Customers",
                    "title": c.name,
                    "sub": c.email or c.phone or c.company or c.get_source_display(),
                    "url": reverse("crm:customer", args=[c.pk]),
                    "icon": "fa-solid fa-user-tie",
                })
            for o in Opportunity.objects.select_related("customer").filter(
                Q(title__icontains=q) | Q(reference__icontains=q) | Q(customer__name__icontains=q)
            )[:5]:
                results.append({
                    "group": "Opportunities",
                    "title": o.title,
                    "sub": f"{o.customer.name} · {o.get_status_display()} · {o.reference}",
                    "url": reverse("crm:opportunity", args=[o.pk]),
                    "icon": "fa-solid fa-filter",
                })
            for fu in global_followups.visible_followups(request.user).select_related("channel").filter(
                Q(title__icontains=q) | Q(note__icontains=q) | Q(related_label__icontains=q)
            )[:5]:
                results.append({
                    "group": "Follow-ups",
                    "title": fu.title,
                    "sub": f"{fu.channel_name} · {fu.get_status_display()}",
                    "url": fu.safe_related_url or reverse("core:follow-ups"),
                    "icon": "fa-regular fa-clock",
                })
            for proj in Project.objects.visible_to(request.user).filter(Q(name__icontains=q) | Q(description__icontains=q))[:4]:
                results.append({
                    "group": "Projects",
                    "title": proj.name,
                    "sub": proj.get_status_display(),
                    "url": reverse("pms:project", args=[proj.pk]),
                    "icon": "fa-solid fa-diagram-project",
                })

        return JsonResponse({"items": results})


class BackgroundJobDetailView(CoreViewMixin, TemplateView):
    """One job run: what it was, when it started and finished, how long it took, its parameters, result and error."""

    template_name = "core/job_detail.html"

    def get_context_data(self, **kwargs):
        job = get_object_or_404(JobRunLog, pk=kwargs["pk"])
        others = list(JobRunLog.objects.filter(job_name=job.job_name).exclude(pk=job.pk).order_by("-started_at")[:12])
        done = [j for j in [job, *others] if j.duration_ms is not None]
        recent = list(reversed(done[:20]))
        return super().get_context_data(
            job=job, info=core_jobs.describe_job(job), duration=core_jobs.human_duration(job.duration_ms),
            params_json=json.dumps(job.params, indent=2, ensure_ascii=False) if job.params else "",
            others=[(o, core_jobs.human_duration(o.duration_ms)) for o in others],
            avg=core_jobs.human_duration(int(sum(j.duration_ms for j in done) / len(done)) if done else None),
            duration_chart={"type": "bar", "labels": [timezone.localtime(j.started_at).strftime("%d %b %H:%M") for j in recent],
                            "datasets": [{"label": "Seconds", "data": [round(j.duration_ms / 1000, 1) for j in recent]}]},
            **kwargs)


class BackgroundJobListView(CoreViewMixin, ListView):
    """Monitor Redis queues, Dramatiq actor runs, and failed/stuck webhooks & ingestion jobs."""

    template_name = "core/jobs.html"
    context_object_name = "jobs_list"
    paginate_by = 25

    def get_queryset(self):
        qs = JobRunLog.objects.order_by("-started_at")
        q = self.request.GET.get("q", "").strip()
        queue = self.request.GET.get("queue", "").strip()
        status = self.request.GET.get("status", "").strip()
        if q:
            qs = qs.filter(Q(job_name__icontains=q) | Q(detail__icontains=q) | Q(error__icontains=q) | Q(message_id__icontains=q))
        if queue:
            qs = qs.filter(queue=queue)
        if status in JobRunLog.Status.values:
            qs = qs.filter(status=status)
        return qs

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "csv":
            rows = (
                [j.job_name, j.queue, j.get_status_display(), j.duration_ms or "", j.retries, j.detail, j.error, j.started_at.isoformat()]
                for j in self.get_queryset()[:2000].iterator(chunk_size=250)
            )
            return csv_response("background_jobs.csv", ["Job", "Queue", "Status", "Duration (ms)", "Retries", "Detail", "Error", "Started At"], rows)
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if not has_role(request.user, ADMIN):
            raise PermissionDenied("This needs the Admin role.")
        action = request.POST.get("action", "")
        if action == "retry-webhooks":
            from meta_connector.services.maintenance import retry_webhooks

            fixed, failing = retry_webhooks()
            audit.log_event(request, app="core", action="webhook_retried", target_label=f"{fixed} fixed, {failing} failing", target_url="/core/jobs/")
            messages.success(request, f"Retried webhooks: {fixed} processed, {failing} still failing.")
        elif action == "clear-old":
            cutoff = timezone.now() - timedelta(days=7)
            deleted, _ = JobRunLog.objects.filter(started_at__lt=cutoff).exclude(status=JobRunLog.Status.RUNNING).delete()
            audit.log_event(request, app="core", action="jobs_pruned", target_label=f"{deleted} old job log(s)", target_url="/core/jobs/")
            messages.success(request, f"Removed {deleted} job log(s) older than 7 days.")
        return redirect("core:jobs")

    def get_context_data(self, **kwargs):
        from hello_guy_ai.models import Document, Run
        from meta_connector.services.maintenance import problem_webhooks

        queues_info = core_jobs.inspect_queues()
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            queue_filter=self.request.GET.get("queue", "").strip(),
            status_filter=self.request.GET.get("status", "").strip(),
            queues_info=queues_info,
            queue_choices=JobRunLog.objects.values_list("queue", flat=True).distinct().order_by("queue"),
            status_choices=JobRunLog.Status.choices,
            failed_webhooks_count=problem_webhooks().count(),
            failed_docs_count=Document.objects.filter(status=Document.Status.FAILED).count(),
            running_ai_count=Run.objects.filter(status__in=[Run.Status.RUNNING, Run.Status.PAUSED]).count(),
            job_stats=self._stats(),
            **kwargs,
        )

    def paginate_queryset(self, queryset, page_size):
        paginator, page, rows, has_other = super().paginate_queryset(queryset, page_size)
        for job in rows:  # one page (25 rows): a small lookup each is fine
            job.info = core_jobs.describe_job(job)
            job.human = core_jobs.human_duration(job.duration_ms)
        return paginator, page, rows, has_other

    @staticmethod
    def _stats() -> dict:
        from django.db.models import Avg

        day = JobRunLog.objects.filter(started_at__gte=timezone.now() - timedelta(hours=24))
        agg = day.aggregate(runs=Count("id"), failed=Count("id", filter=Q(status=JobRunLog.Status.FAILED)), avg=Avg("duration_ms"))
        return {"runs": agg["runs"], "failed": agg["failed"], "avg": core_jobs.human_duration(int(agg["avg"]) if agg["avg"] else None),
                "running": JobRunLog.objects.filter(status=JobRunLog.Status.RUNNING).count()}


class SchedulerListView(CoreViewMixin, TemplateView):
    """Unified view of all periodic system schedulers and cron-based AI triggers."""

    template_name = "core/schedulers.html"

    def post(self, request, *args, **kwargs):
        if not has_role(request.user, ADMIN):
            raise PermissionDenied("This needs the Admin role.")
        action = request.POST.get("action", "")
        if action == "run-now":
            key = (request.POST.get("job_key") or "").strip()
            try:
                msg = core_jobs.run_scheduled_job(key, request_or_user=request)
                messages.success(request, msg)
            except Exception as exc:
                messages.error(request, f"Could not run job: {exc}")
        elif action == "toggle-trigger":
            from hello_guy_ai.models import Trigger

            tid = int_or(request.POST.get("trigger_id"), 0)
            trig = get_object_or_404(Trigger, pk=tid)
            trig.enabled = not trig.enabled
            trig.save(update_fields=["enabled", "updated_at"])
            audit.log_event(
                request,
                app="hello_guy_ai",
                action="trigger_toggled",
                target_label=f"{trig.name} ({'enabled' if trig.enabled else 'disabled'})",
                target_url="/core/schedulers/",
            )
            messages.success(request, f"Trigger \"{trig.name}\" {'enabled' if trig.enabled else 'disabled'}.")
        return redirect("core:schedulers")

    def get_context_data(self, **kwargs):
        q = self.request.GET.get("q", "").strip()
        category = self.request.GET.get("category", "").strip()
        rows = core_jobs.scheduled_jobs_status()
        categories = sorted({r["category"] for r in rows})
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r["name"].lower() or ql in r["schedule"].lower() or ql in r["summary"].lower()]
        if category:
            rows = [r for r in rows if r["category"] == category]
        return super().get_context_data(
            schedulers=rows,
            categories=categories,
            q=q,
            category_filter=category,
            **kwargs,
        )


class SystemHealthView(CoreViewMixin, TemplateView):
    """Live infrastructure & integration health snapshot."""

    template_name = "core/health.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(health=core_jobs.system_health_snapshot(), **kwargs)


class TeamRoleListView(CoreViewMixin, ListView):
    """Manage platform users and their roles (Admin only)."""

    template_name = "core/users.html"
    context_object_name = "users_list"
    paginate_by = 25
    role = ADMIN
    edit_role = ADMIN

    def get_queryset(self):
        User = get_user_model()
        qs = User.objects.prefetch_related("groups").order_by("-is_active", "username")
        q = self.request.GET.get("q", "").strip()
        role_filter = self.request.GET.get("role", "").strip()
        status = self.request.GET.get("status", "").strip()
        if q:
            qs = qs.filter(Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(email__icontains=q))
        if role_filter in ROLES:
            if role_filter == ADMIN:
                qs = qs.filter(Q(is_superuser=True) | Q(groups__name=ADMIN)).distinct()
            else:
                qs = qs.filter(groups__name=role_filter, is_superuser=False).distinct()
        elif role_filter == "none":
            qs = qs.filter(is_superuser=False).exclude(groups__name__in=ROLES)
        if status == "active":
            qs = qs.filter(is_active=True)
        elif status == "inactive":
            qs = qs.filter(is_active=False)
        return qs

    def post(self, request, *args, **kwargs):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        from django.core.validators import validate_email

        User = get_user_model()
        action = request.POST.get("action", "")
        email = (request.POST.get("email") or "").strip()
        first_name = (request.POST.get("first_name") or "").strip()[:150]
        last_name = (request.POST.get("last_name") or "").strip()[:150]
        password = request.POST.get("password") or ""
        try:
            if email:
                validate_email(email)
            if action == "create-user":
                username = (request.POST.get("username") or "").strip()
                role = request.POST.get("role", "")
                if not username:
                    raise ValidationError("Username is required.")
                if User.objects.filter(username__iexact=username).exists():
                    raise ValidationError(f"Username \"{username}\" already exists.")
                if role not in ROLES:
                    raise ValidationError("Pick a valid role.")
                validate_password(password, User(username=username, email=email, first_name=first_name))
                u = User.objects.create_user(username=username, email=email, password=password, first_name=first_name, last_name=last_name)
                set_role(u, role)
                audit.log_event(request, app="core", action="user_created", target_label=f"{username} ({role})", target_url="/core/users/")
                messages.success(request, f"Created user \"{username}\" with role {role}.")
                return redirect("core:users")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect("core:users")

        member = get_object_or_404(User, pk=int_or(request.POST.get("user_id"), 0))
        if member.get_username() == ai_settings.PUBLIC_USER:
            messages.warning(request, "The website AI account is a system account; changing it would break website and WhatsApp chat.")
        elif member == request.user and action in ("set-role", "toggle-active"):
            messages.warning(request, "You cannot change your own role or active state.")
        elif action == "set-role":
            role = request.POST.get("role", "")
            if role in ROLES:
                set_role(member, role)
                audit.log_event(request, app="core", action="role_changed", target_label=f"{member.username} -> {role}", target_url="/core/users/")
                messages.success(request, f"Updated {member.username} to {role}.")
        elif action == "toggle-active":
            member.is_active = not member.is_active
            member.save(update_fields=["is_active"])
            audit.log_event(
                request,
                app="core",
                action="user_status_changed",
                target_label=f"{member.username} ({'active' if member.is_active else 'inactive'})",
                target_url="/core/users/",
            )
            messages.success(request, f"{member.username} is now {'active' if member.is_active else 'inactive'}.")
        elif action == "edit-user":
            member.first_name, member.last_name, member.email = first_name, last_name, email
            member.save(update_fields=["first_name", "last_name", "email"])
            audit.log_event(request, app="core", action="user_updated", target_label=member.username, target_url="/core/users/")
            messages.success(request, f"Saved {member.username}'s details.")
        elif action == "reset-password":
            try:
                validate_password(password, member)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return redirect("core:users")
            member.set_password(password)
            member.save(update_fields=["password"])
            audit.log_event(request, app="core", action="password_reset", target_label=member.username, target_url="/core/users/")
            messages.success(request, f"New password set for {member.username}. Share it privately.")
        return redirect("core:users")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            role_filter=self.request.GET.get("role", "").strip(),
            status_filter=self.request.GET.get("status", "").strip(),
            roles=ROLES,
            role_help=ROLE_HELP,
            system_username=ai_settings.PUBLIC_USER,
            **kwargs,
        )
        ctx["user_rows"] = [(u, get_role(u)) for u in ctx["users_list"]]
        return ctx


class AuditLogListView(CoreViewMixin, ListView):
    """Searchable platform-wide audit log (Admin only)."""

    template_name = "core/audit.html"
    context_object_name = "logs"
    paginate_by = 25
    role = ADMIN
    edit_role = ADMIN

    def get_queryset(self):
        qs = AuditLog.objects.select_related("actor").order_by("-created_at")
        q = self.request.GET.get("q", "").strip()
        app = self.request.GET.get("app", "").strip()
        action = self.request.GET.get("action", "").strip()
        if q:
            qs = qs.filter(Q(target_label__icontains=q) | Q(action__icontains=q) | Q(actor__username__icontains=q))
        if app:
            qs = qs.filter(app=app)
        if action:
            qs = qs.filter(action=action)
        return qs

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "csv":
            rows = (
                [l.created_at.isoformat(), l.actor.username if l.actor else "System", l.app, l.action, l.target_label, l.ip_address or ""]
                for l in self.get_queryset()[:2000].iterator(chunk_size=250)
            )
            return csv_response("audit_log.csv", ["Timestamp", "Actor", "App", "Action", "Target", "IP"], rows)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            app_filter=self.request.GET.get("app", "").strip(),
            action_filter=self.request.GET.get("action", "").strip(),
            app_choices=AuditLog.objects.values_list("app", flat=True).distinct().order_by("app"),
            action_choices=AuditLog.objects.values_list("action", flat=True).distinct().order_by("action"),
            **kwargs,
        )


class BriefListView(CoreViewMixin, ListView):
    """Unified Briefs & Action Plans hub across manual, auto-hooked, scheduled, and AI briefs."""

    template_name = "core/briefs.html"
    context_object_name = "briefs_list"
    paginate_by = 20

    def get_queryset(self):
        core_briefs.ensure_default_categories()
        qs = Brief.objects.select_related("category", "target_content_type").order_by("-is_pinned", "-brief_date", "-created_at")
        if not has_role(self.request.user, ADMIN):
            from django.contrib.contenttypes.models import ContentType
            from pms.models import Project, Task

            visible_proj_ids = [
                str(pk) for pk in Project.objects.visible_to(self.request.user).values_list("pk", flat=True)
            ]
            visible_task_ids = [
                str(pk)
                for pk in Task.objects.filter(
                    project_id__in=Project.objects.visible_to(self.request.user).values("pk")
                ).values_list("pk", flat=True)
            ]
            proj_ct = ContentType.objects.get_for_model(Project)
            task_ct = ContentType.objects.get_for_model(Task)
            qs = qs.exclude(
                Q(target_content_type=proj_ct) & ~Q(target_object_id__in=visible_proj_ids)
            ).exclude(
                Q(target_content_type=task_ct) & ~Q(target_object_id__in=visible_task_ids)
            )
        q = self.request.GET.get("q", "").strip()
        cat = self.request.GET.get("category", "").strip()
        src = self.request.GET.get("source", "").strip()
        scope = self.request.GET.get("app_scope", "").strip()
        status = self.request.GET.get("status", "").strip()
        if q:
            qs = qs.filter(
                Q(title__icontains=q)
                | Q(summary__icontains=q)
                | Q(target_label__icontains=q)
                | Q(agent_id__icontains=q)
                | Q(category__name__icontains=q)
            )
        if cat:
            qs = qs.filter(category__slug=cat)
        if src:
            qs = qs.filter(source=src)
        if scope:
            qs = qs.filter(app_scope=scope)
        if status:
            qs = qs.filter(status=status)
        else:
            qs = qs.exclude(status=Brief.Status.ARCHIVED)
        return qs

    def get(self, request, *args, **kwargs):
        if request.GET.get("export") == "csv":
            rows = (
                [
                    r.brief_date.isoformat(),
                    r.title,
                    r.category_name,
                    r.get_source_display(),
                    r.app_scope,
                    r.agent_id or "Manual/System",
                    r.get_status_display(),
                    r.summary,
                ]
                for r in self.get_queryset()[:2000].iterator(chunk_size=250)
            )
            return csv_response(
                "workspace_briefs.csv",
                ["Date", "Title", "Category", "Source", "App Scope", "Agent", "Status", "Summary"],
                rows,
            )
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if not has_role(request.user, AGENT):
            raise PermissionDenied("This needs the Agent or Admin role.")
        action = request.POST.get("action", "create")
        if action == "generate-daily":
            row = core_briefs.create_daily_workspace_brief(
                category_name="Daily Plan", user=request.user, notify_users=False
            )
            messages.success(request, f"Generated \"{row.title}\".")
            return redirect("core:brief-detail", pk=row.pk)
        if action == "generate-eod":
            row = core_briefs.create_daily_workspace_brief(
                category_name="EOD Recap", user=request.user, notify_users=False
            )
            messages.success(request, f"Generated \"{row.title}\".")
            return redirect("core:brief-detail", pk=row.pk)

        title = (request.POST.get("title") or "").strip()[:200]
        if not title:
            messages.error(request, "Brief title is required.")
            return redirect("core:briefs")

        new_cat_name = (request.POST.get("new_category") or "").strip()[:60]
        cat_id = int_or(request.POST.get("category_id"), 0)
        cat_arg = new_cat_name or (BriefCategory.objects.filter(pk=cat_id).first() if cat_id else None) or "General"

        row = core_briefs.create_brief(
            title=title,
            category=cat_arg,
            source=Brief.Source.MANUAL,
            app_scope=request.POST.get("app_scope", "core"),
            summary=request.POST.get("summary", ""),
            key_points=request.POST.get("key_points_text", ""),
            next_plan=request.POST.get("next_plan_text", ""),
            notes=request.POST.get("notes", ""),
            created_by=request.user,
            notify_users=False,
        )
        messages.success(request, f"Saved brief \"{row.title}\".")
        return redirect("core:brief-detail", pk=row.pk)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            category_filter=self.request.GET.get("category", "").strip(),
            source_filter=self.request.GET.get("source", "").strip(),
            scope_filter=self.request.GET.get("app_scope", "").strip(),
            status_filter=self.request.GET.get("status", "").strip(),
            categories=BriefCategory.objects.filter(is_active=True).order_by("name"),
            source_choices=Brief.Source.choices,
            status_choices=Brief.Status.choices,
            scope_choices=core_briefs.APP_SCOPES,
            **kwargs,
        )


class BriefCategoryListView(CoreViewMixin, ListView):
    """Manage user-created and built-in Brief Categories."""

    template_name = "core/brief_categories.html"
    context_object_name = "categories_list"
    paginate_by = 25

    def get_queryset(self):
        core_briefs.ensure_default_categories()
        qs = BriefCategory.objects.annotate(usage_count=Count("briefs")).order_by("name")
        q = self.request.GET.get("q", "").strip()
        status = self.request.GET.get("status", "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q))
        if status == "active":
            qs = qs.filter(is_active=True)
        elif status == "inactive":
            qs = qs.filter(is_active=False)
        return qs

    def post(self, request, *args, **kwargs):
        if not has_role(request.user, AGENT):
            raise PermissionDenied("This needs the Agent or Admin role.")
        action = request.POST.get("action", "")
        if action == "create":
            name = (request.POST.get("name") or "").strip()[:60]
            color = request.POST.get("color", "indigo")
            icon = (request.POST.get("icon") or "fa-solid fa-file-lines").strip()[:50]
            if not name:
                messages.error(request, "Category name is required.")
            else:
                cat = core_briefs.get_or_create_category(name, icon=icon, color=color, user=request.user)
                audit.log_event(
                    request, app="core", action="brief_category_saved", target_label=cat.name, target_url="/core/briefs/categories/"
                )
                messages.success(request, f"Category \"{cat.name}\" ready.")
        elif action == "toggle":
            cat = get_object_or_404(BriefCategory, pk=int_or(request.POST.get("id"), 0))
            cat.is_active = not cat.is_active
            cat.save(update_fields=["is_active"])
            messages.success(request, f"Category \"{cat.name}\" {'activated' if cat.is_active else 'deactivated'}.")
        elif action == "delete":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("This needs the Admin role.")
            cat = get_object_or_404(BriefCategory, pk=int_or(request.POST.get("id"), 0))
            name = cat.name
            cat.delete()
            audit.log_event(
                request, app="core", action="brief_category_deleted", target_label=name, target_url="/core/briefs/categories/"
            )
            messages.success(request, f"Deleted category \"{name}\".")
        return redirect("core:brief-categories")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            status_filter=self.request.GET.get("status", "").strip(),
            color_choices=BriefCategory.COLOR_CHOICES,
            **kwargs,
        )


class BriefDetailView(CoreViewMixin, TemplateView):
    """Detailed view of one Brief with live checklist toggle & 1-click Follow-up creation."""

    template_name = "core/brief_detail.html"

    def dispatch(self, request, *args, **kwargs):
        resp = super().dispatch(request, *args, **kwargs)
        return resp

    def _get_brief(self):
        if not hasattr(self, "_cached_brief"):
            obj = get_object_or_404(Brief.objects.select_related("category"), pk=self.kwargs["pk"])
            if not has_role(self.request.user, ADMIN) and obj.target_content_type_id:
                ct = obj.target_content_type
                model_key = f"{ct.app_label}.{ct.model}"
                if model_key in ("pms.project", "pms.task"):
                    try:
                        core_briefs.resolve_target(model_key, obj.target_object_id, user=self.request.user)
                    except PermissionError:
                        raise PermissionDenied("You do not have access to this project brief.")
                    except Exception:
                        pass
            self._cached_brief = obj
        return self._cached_brief

    @property
    def brief(self):
        return self._get_brief()

    def post(self, request, *args, **kwargs):
        if not has_role(request.user, AGENT):
            raise PermissionDenied("This needs the Agent or Admin role.")
        action = request.POST.get("action", "")
        obj = self._get_brief()

        if action == "toggle-step":
            idx = int_or(request.POST.get("step_index"), -1)
            try:
                core_briefs.toggle_plan_step(obj, idx)
            except IndexError:
                messages.error(request, "Invalid checklist step.")
        elif action == "convert-followup":
            idx = int_or(request.POST.get("step_index"), -1)
            try:
                fu = core_briefs.convert_step_to_followup(obj, idx, user=request.user)
                messages.success(request, f"Added to Follow-ups: \"{fu.title}\".")
            except IndexError:
                messages.error(request, "Invalid action step.")
        elif action == "toggle-pin":
            obj.is_pinned = not obj.is_pinned
            obj.save(update_fields=["is_pinned", "updated_at"])
            messages.success(request, "Pinned brief." if obj.is_pinned else "Unpinned brief.")
        elif action == "set-status":
            new_status = request.POST.get("status", "")
            if new_status in Brief.Status.values:
                obj.status = new_status
                obj.save(update_fields=["status", "updated_at"])
                messages.success(request, f"Marked as {obj.get_status_display()}.")
        elif action == "delete":
            if not has_role(request.user, ADMIN):
                raise PermissionDenied("This needs the Admin role.")
            title = obj.title
            obj.delete()
            audit.log_event(request, app="core", action="brief_deleted", target_label=title, target_url="/core/briefs/")
            messages.success(request, f"Deleted brief \"{title}\".")
            return redirect("core:briefs")

        return redirect("core:brief-detail", pk=obj.pk)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            brief=self._get_brief(),
            status_choices=Brief.Status.choices,
            **kwargs,
        )


class BriefGenerateView(RoleRequiredMixin, View):
    """Contextual 1-click brief generator for a Meeting, Customer, Opportunity, Project, or Workspace."""

    role = AGENT
    http_method_names = ["post"]

    def post(self, request):
        model_key = (request.POST.get("model") or "").strip().lower()
        object_id = (request.POST.get("object_id") or "").strip()
        if model_key and object_id:
            try:
                target = core_briefs.resolve_target(model_key, object_id, user=request.user)
            except PermissionError:
                raise PermissionDenied("You do not have access to this record.")
            except Exception:
                messages.error(request, "Could not find target record to generate brief.")
                return redirect_next(request, "core:briefs")
            if model_key == "crm.meeting":
                row = core_briefs.create_meeting_prep(target, user=request.user, source=Brief.Source.MANUAL)
            elif model_key == "pms.project":
                row = core_briefs.create_project_brief(target, user=request.user, source=Brief.Source.MANUAL)
            elif model_key == "crm.customer":
                row = core_briefs.create_customer_brief(target, user=request.user, source=Brief.Source.MANUAL)
            elif model_key == "crm.opportunity":
                row = core_briefs.create_opportunity_brief(target, user=request.user, source=Brief.Source.MANUAL)
            else:
                row = core_briefs.create_brief(
                    title=f"Brief · {target}",
                    category="General",
                    source=Brief.Source.MANUAL,
                    app_scope=target._meta.app_label,
                    target=target,
                    created_by=request.user,
                    notify_users=False,
                )
            messages.success(request, f"Brief ready: \"{row.title}\".")
            return redirect("core:brief-detail", pk=row.pk)

        category_name = (request.POST.get("category") or "Daily Plan").strip()
        row = core_briefs.create_daily_workspace_brief(category_name=category_name, user=request.user, notify_users=False)
        messages.success(request, f"Generated \"{row.title}\".")
        return redirect("core:brief-detail", pk=row.pk)

