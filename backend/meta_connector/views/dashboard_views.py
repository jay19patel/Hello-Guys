from meta_connector.roles import RoleRequiredMixin
from django.core.paginator import Paginator
from django.views.generic import TemplateView, View
from django.db.models import Count, Max
from django.http import JsonResponse
from meta_connector.models import Message, Contact, PlatformAccount, WebhookLog
from meta_connector.services.token_service import TokenService
from .insights_views import insights_context, parse_days


class DashboardIndexView(RoleRequiredMixin, TemplateView):
    """
    Renders the unified dashboard HTML UI overview.
    Accessible at: /dashboard/
    """
    template_name = 'dashboard/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(insights_context(parse_days(self.request)))
        context['total_contacts'] = Contact.objects.count()
        context['recent_messages'] = Message.objects.select_related('platform_account', 'contact', 'sent_by').order_by('-created_at')[:12]
        contacts_qs = (
            Contact.objects.select_related('platform_account')
            .annotate(msg_count=Count('messages'))
            .order_by('-last_message_at', '-first_seen')
        )
        context['all_contacts'] = Paginator(contacts_qs, 25).get_page(self.request.GET.get('page'))
        TokenService.refresh_stale()
        context['token_alerts'] = TokenService.alerts()

        return context


class DashboardOverviewAPIView(RoleRequiredMixin, View):
    """
    JSON REST metrics endpoint.
    Accessible at: /api/meta/dashboard/api/overview/
    """
    def get(self, request, *args, **kwargs):
        data = {
            'total_platform_accounts': PlatformAccount.objects.filter(is_active=True).count(),
            'total_contacts': Contact.objects.count(),
            'total_messages': Message.objects.count(),
            'incoming_messages': Message.objects.filter(direction='incoming').count(),
            'outgoing_messages': Message.objects.filter(direction='outgoing').count(),
            'total_webhooks': WebhookLog.objects.count(),
        }
        # Changes on any new/updated message, new contact, or new webhook; the dashboard polls this.
        latest = Message.objects.aggregate(m=Max('updated_at'))['m']
        latest_contact = Contact.objects.aggregate(c=Max('last_message_at'))['c']
        data_version = f"{latest}|{latest_contact}|{data['total_contacts']}|{data['total_webhooks']}"
        return JsonResponse({'status': 'ok', 'metrics': data, 'version': data_version})
