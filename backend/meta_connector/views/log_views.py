"""Meta Inbox > Activity: every message and raw webhook in one searchable place."""

import json

from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import ListView

from meta_connector.models import Message, PlatformAccount, WebhookLog
from hello_guy_ai.conf import ai_settings
from meta_connector.roles import ADMIN, VIEWER, RoleRequiredMixin


class FilteredListView(RoleRequiredMixin, ListView):
    """A paginated list with ?q= search, ?account= and a status filter (components/_pagination keeps them)."""
    paginate_by = 50
    filters: tuple[str, ...] = ("q", "account")

    def param(self, name: str) -> str:
        return self.request.GET.get(name, "").strip()

    def by_account(self, qs):
        account = self.param("account")
        return qs.filter(platform_account_id=account) if account.isdigit() else qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["f"] = {name: self.param(name) for name in self.filters}
        ctx["accounts"] = PlatformAccount.objects.order_by("platform", "display_name")
        return ctx


class MessageLogView(FilteredListView):
    role = VIEWER
    template_name = "dashboard/log_messages.html"
    context_object_name = "rows"
    filters = ("q", "account", "direction", "status")

    def get_queryset(self):
        qs = self.by_account(Message.objects.select_related("contact", "platform_account", "sent_by"))
        if q := self.param("q"):
            qs = qs.filter(Q(message_text__icontains=q) | Q(caption__icontains=q) | Q(contact__name__icontains=q)
                           | Q(contact__username__icontains=q) | Q(contact__phone__icontains=q))
        if (direction := self.param("direction")) in (Message.DIRECTION_INCOMING, Message.DIRECTION_OUTGOING):
            qs = qs.filter(direction=direction)
        if (status := self.param("status")) in dict(Message.STATUS_CHOICES):
            qs = qs.filter(status=status)
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["statuses"] = Message.STATUS_CHOICES
        ctx["bot_username"] = ai_settings.PUBLIC_USER  # its replies show as "AI assistant"
        return ctx


class AutoDMRedirectView(RoleRequiredMixin, View):
    """Old global Auto-DM pages: Auto-DM now lives on each Instagram account's page."""
    role = VIEWER

    def get(self, request, logs=False):
        accounts = list(PlatformAccount.objects.filter(platform=PlatformAccount.PLATFORM_INSTAGRAM, is_active=True)[:2])
        if len(accounts) == 1:
            return redirect(reverse("dashboard-account", args=[accounts[0].pk]) + ("#comment-activity" if logs else "#default-rule"))
        messages.info(request, "Auto-DM is set per Instagram account. Open an Instagram account to manage it."
                      if accounts else "Auto-DM works with Instagram. Connect an Instagram account to use it.")
        return redirect("dashboard-settings")


class WebhookLogView(FilteredListView):
    """Raw webhooks from Meta (Admin: payloads can hold personal data)."""
    role = edit_role = ADMIN
    template_name = "dashboard/log_webhooks.html"
    context_object_name = "rows"
    filters = ("q", "platform", "status")

    def get_queryset(self):
        qs = WebhookLog.objects.all()
        if platform := self.param("platform"):
            qs = qs.filter(platform=platform)
        status = self.param("status")
        if status == "failed":
            qs = qs.filter(processed=False).exclude(error_message="")
        elif status == "pending":
            qs = qs.filter(processed=False, error_message="")
        elif status == "processed":
            qs = qs.filter(processed=True)
        if q := self.param("q"):
            qs = qs.filter(error_message__icontains=q)
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["platforms"] = WebhookLog.objects.exclude(platform="").values_list("platform", flat=True).distinct().order_by("platform")
        ctx["failed_count"] = WebhookLog.objects.filter(processed=False).exclude(error_message="").count()
        for log in ctx["rows"]:
            log.payload_pretty = json.dumps(log.payload, indent=2, ensure_ascii=False)
        return ctx

    def post(self, request):
        from meta_connector.services.webhook_processor import process_webhook_payload

        log_id = request.POST.get("log_id", "")
        log = get_object_or_404(WebhookLog, pk=log_id if log_id.isdigit() else 0)
        process_webhook_payload(log.pk)
        log.refresh_from_db()
        if log.processed:
            messages.success(request, f"Webhook #{log.pk} processed.")
        else:
            messages.warning(request, f"Webhook #{log.pk} still failing: {log.error_message[:200]}")
        return redirect(request.get_full_path())
