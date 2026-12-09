from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from core.audit import log_event
from core.safety import redirect_next
from meta_connector.forms import MetaConfigForm, PlatformAccountForm
from meta_connector.models import MetaConfig, PlatformAccount
from core.roles import ADMIN, RoleRequiredMixin
from meta_connector.providers import CHANNELS, get_provider
from meta_connector.services.maintenance import retry_webhooks
from meta_connector.services.token_service import TokenService


class WebhookActionsView(RoleRequiredMixin, View):
    """Banner buttons: retry failed/stuck webhooks, or dismiss the bad-signature warning."""
    role = edit_role = ADMIN
    http_method_names = ['post']

    def post(self, request):
        if request.POST.get('action') == 'retry':
            fixed, failing = retry_webhooks()
            level = messages.success if not failing else messages.warning
            level(request, f"Re-processed {fixed} webhook(s)." + (f" {failing} still failing; open Meta → Webhook Logs to see why." if failing else ''))
        elif request.POST.get('action') == 'dismiss_signature':
            MetaConfig.objects.filter(pk=MetaConfig.get_solo().pk).update(signature_failures=0, last_signature_failure_at=None)
            messages.success(request, "Signature warning cleared.")
        return redirect_next(request, 'dashboard')


class SettingsView(RoleRequiredMixin, View):
    """Dashboard > Settings: an overview of the Meta app, webhook and accounts. Each one is edited on its own page;
    team & roles live in Core > Users."""
    role = edit_role = ADMIN

    def get(self, request):
        if (edit_id := request.GET.get('edit', '')).isdigit():  # old "?edit=<id>#account-form" links
            return redirect('dashboard-account-edit', pk=int(edit_id))
        TokenService.refresh_stale()
        return render(request, 'dashboard/settings.html', {
            'token_alerts': TokenService.alerts(),
            'config': MetaConfig.get_solo(),
            'accounts': PlatformAccount.objects.all(),
            'webhook_url': request.build_absolute_uri(reverse('meta_connector:meta-webhook')),
            'channels': CHANNELS.values(),
        })

    def post(self, request):
        account_id = request.POST.get('account_id', '')
        account = get_object_or_404(PlatformAccount, pk=account_id) if account_id.isdigit() else None
        if request.POST.get('action') in ('check_token', 'verify') and account:
            verify_and_report(request, account)
        return redirect('dashboard-settings')


def verify_and_report(request, account: PlatformAccount) -> None:
    """Shared by Settings and the account page: run the live check, show it, and audit it."""
    level, text = TokenService.verify(account)
    {'ok': messages.success, 'warn': messages.warning}.get(level, messages.error)(request, f"{account.display_name}: {text}")
    log_event(request, app="meta", action=f"verify_connection:{level}", target_label=account.display_name,
              target_url=reverse('dashboard-account', args=[account.pk]))


class MetaAppView(RoleRequiredMixin, View):
    """The Meta app itself: App Secret (webhook signatures), verify token, Graph API version."""
    role = edit_role = ADMIN

    def get(self, request, form=None):
        config = MetaConfig.get_solo()
        return render(request, 'dashboard/meta_app.html', {
            'config': config,
            'form': form or MetaConfigForm(instance=config),
            'webhook_url': request.build_absolute_uri(reverse('meta_connector:meta-webhook')),
            'channels': CHANNELS.values(),
        })

    def post(self, request):
        form = MetaConfigForm(request.POST, instance=MetaConfig.get_solo())
        if not form.is_valid():
            return self.get(request, form=form)
        form.save()
        messages.success(request, "Meta app settings saved.")
        return redirect('dashboard-settings')


class AccountFormView(RoleRequiredMixin, View):
    """Add or edit one WhatsApp / Instagram / Facebook / Telegram account on its own page."""
    role = edit_role = ADMIN

    def get(self, request, pk=None, form=None):
        account = get_object_or_404(PlatformAccount, pk=pk) if pk else None
        initial = {'platform': request.GET['platform']} if request.GET.get('platform') in dict(PlatformAccount.PLATFORM_CHOICES) else None
        return render(request, 'dashboard/account_form.html', {
            'form': form or PlatformAccountForm(instance=account, initial=initial),
            'account': account,
            'webhook_url': request.build_absolute_uri(reverse('meta_connector:meta-webhook')),
            'verify_token': MetaConfig.get_solo().verify_token,
        })

    def post(self, request, pk=None):
        account = get_object_or_404(PlatformAccount, pk=pk) if pk else None
        if request.POST.get('action') == 'delete' and account:
            if account.messages.exists() or account.contacts.exists():
                # Keep message history: deactivate instead of cascading deletes.
                account.is_active = False
                account.save(update_fields=['is_active'])
                messages.warning(request, f"'{account.display_name}' has history, so it was deactivated instead of deleted.")
            else:
                account.delete()
                messages.success(request, "Account deleted.")
            return redirect('dashboard-settings')
        form = PlatformAccountForm(request.POST, instance=account)
        if not form.is_valid():
            return self.get(request, pk=pk, form=form)
        saved = form.save()
        messages.success(request, f"Account '{saved.display_name}' saved. {form.token_note}".strip())
        if (provider := get_provider(saved.platform)) and saved.is_active:
            path = reverse('meta_connector:provider-webhook', args=[saved.platform, saved.pk])
            # Telegram refuses http:// hooks, so a dashboard opened at http://127.0.0.1 registers the ngrok tunnel.
            tunnel = getattr(settings, 'NGROK_DOMAIN', '')
            hook = f"https://{tunnel}{path}" if tunnel and not request.is_secure() else request.build_absolute_uri(path)
            ok, error = provider.setup(saved, hook)
            if not ok:
                messages.error(request, f"{error} The channel needs a public https:// address to reach this server.")
            verify_and_report(request, saved)
        return redirect('dashboard-settings')
