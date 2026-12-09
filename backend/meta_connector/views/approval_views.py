import logging

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views import View
from django.views.generic import ListView

from core.safety import safe_next
from meta_connector.models import PendingAIReply
from core.roles import AGENT, RoleRequiredMixin
from meta_connector.services import SendError, send_message


logger = logging.getLogger(__name__)

# Platform text limits (IG/Messenger 1000, WhatsApp 4096).


class ApprovalQueueView(RoleRequiredMixin, ListView):
    """Queue of AI-drafted replies awaiting human approval before sending."""
    role = AGENT
    template_name = 'dashboard/approvals.html'
    context_object_name = 'approvals'
    paginate_by = 25

    def get_queryset(self):
        status = self.request.GET.get('status', PendingAIReply.STATUS_PENDING)
        qs = PendingAIReply.objects.select_related('contact', 'platform_account', 'trigger_message', 'reviewed_by')
        if status != 'all':
            qs = qs.filter(status=status)
        if platform := self.request.GET.get('platform', '').strip():
            qs = qs.filter(platform_account__platform=platform)
        return qs

    def get_context_data(self, **kwargs):
        from meta_connector.views.log_views import channel_choices

        ctx = super().get_context_data(**kwargs)
        ctx['status_filter'] = self.request.GET.get('status', PendingAIReply.STATUS_PENDING)
        ctx['platform_filter'] = self.request.GET.get('platform', '').strip()
        ctx['channels'] = channel_choices(PendingAIReply.objects.values_list('platform_account__platform', flat=True).distinct())
        ctx['pending_count'] = PendingAIReply.objects.filter(status=PendingAIReply.STATUS_PENDING).count()
        return ctx


class ApprovalActionView(RoleRequiredMixin, View):
    """Approve & send (with optional edits) or reject a pending AI reply."""
    role = edit_role = AGENT

    def post(self, request, pk: int):
        item = get_object_or_404(PendingAIReply.objects.select_related('contact', 'platform_account'), pk=pk)
        next_url = safe_next(request, 'dashboard-approvals')
        action = request.POST.get('action')

        if item.status not in (PendingAIReply.STATUS_PENDING, PendingAIReply.STATUS_FAILED):
            messages.info(request, "This AI draft was already reviewed.")
            return redirect(next_url)

        if action == 'reject':
            rejected = PendingAIReply.objects.filter(
                pk=item.pk, status__in=(PendingAIReply.STATUS_PENDING, PendingAIReply.STATUS_FAILED),
            ).update(status=PendingAIReply.STATUS_REJECTED, reviewed_by=request.user, reviewed_at=timezone.now())
            messages.info(request, "AI draft rejected." if rejected else "This AI draft was already reviewed.")
            return redirect(next_url)

        if action == 'approve':
            if item.contact.is_blocked:
                messages.error(request, "Contact is blocked.")
                return redirect(next_url)
            if not item.platform_account.is_active:
                messages.error(request, "Platform account is inactive.")
                return redirect(next_url)
            text = (request.POST.get('reply_text') or item.draft_text).strip()
            if not text:
                messages.error(request, "Reply text cannot be empty.")
                return redirect(next_url)
            limit = item.platform_account.channel.max_text
            if len(text) > limit:
                messages.error(request, f"Reply is too long for {item.platform_account.channel.label} ({len(text)}/{limit} characters).")
                return redirect(next_url)
            # Recover stale 'sending' rows older than 5 minutes before CAS claim.
            stale_cutoff = timezone.now() - timezone.timedelta(minutes=5)
            PendingAIReply.objects.filter(
                pk=item.pk, status=PendingAIReply.STATUS_SENDING, reviewed_at__lt=stale_cutoff
            ).update(status=PendingAIReply.STATUS_FAILED, error="Previous send attempt timed out.")
            # Compare-and-set claim so a double click / second agent cannot send twice.
            now = timezone.now()
            claimed = PendingAIReply.objects.filter(
                pk=item.pk, status__in=(PendingAIReply.STATUS_PENDING, PendingAIReply.STATUS_FAILED),
            ).update(status=PendingAIReply.STATUS_SENDING, reviewed_by=request.user, reviewed_at=now)
            if not claimed:
                messages.info(request, "This AI draft was already reviewed.")
                return redirect(next_url)
            item.edited_text = text if text != item.draft_text else ''
            item.reviewed_by = request.user
            item.reviewed_at = now
            try:
                sent_msg = send_message(item.contact, text, sent_by=request.user)
                item.status = PendingAIReply.STATUS_APPROVED
                item.sent_message = sent_msg
                item.error = ''
                item.save(update_fields=['status', 'edited_text', 'reviewed_by', 'reviewed_at', 'sent_message', 'error'])
                messages.success(request, f"Approved and sent reply to {item.contact}.")
            except Exception as exc:  # incl. SendError; never leave the row stuck in 'sending'
                if not isinstance(exc, SendError):
                    logger.exception("Approving AI reply %s failed", item.pk)
                item.status = PendingAIReply.STATUS_FAILED
                item.error = str(exc)[:500]
                item.save(update_fields=['status', 'edited_text', 'reviewed_by', 'reviewed_at', 'error'])
                messages.error(request, f"Could not send reply: {exc}")
            return redirect(next_url)

        return redirect(next_url)
