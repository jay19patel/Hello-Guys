import secrets

from django import forms
from meta_connector.models import AutoDMRule, MetaConfig, PlatformAccount
from meta_connector.providers import get_provider
from meta_connector.services.token_service import TokenService


class MetaConfigForm(forms.ModelForm):
    new_app_secret = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        label="App Secret",
        help_text="Meta app → App settings → Basic → App secret (click Show). Leave blank to keep the saved one.",
    )
    clear_app_secret = forms.BooleanField(required=False, label="Remove saved App Secret")

    class Meta:
        model = MetaConfig
        fields = ['app_name', 'verify_token', 'graph_api_version', 'webhook_log_retention_days']
        labels = {'app_name': "App name", 'verify_token': "Webhook verify token", 'graph_api_version': "Graph API version",
                  'webhook_log_retention_days': "Keep webhook logs (days)"}
        help_texts = {
            'app_name': "Only for your reference.",
            'verify_token': "Any secret word. Paste the same value in Meta → Webhooks → Verify token.",
            'graph_api_version': "e.g. v22.0. Change only when Meta retires the current version.",
            'webhook_log_retention_days': "Raw webhook logs older than this are deleted. Failed ones are kept 90 days.",
        }

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.cleaned_data.get('clear_app_secret'):
            instance.app_secret = ''
        elif self.cleaned_data.get('new_app_secret'):
            instance.app_secret = self.cleaned_data['new_app_secret'].strip()
        if commit:
            instance.save()
        return instance


class PlatformAccountForm(forms.ModelForm):
    raw_access_token = forms.CharField(
        required=False,
        widget=forms.PasswordInput(render_value=False),
        label="Access token",
        help_text="Paste a System User, Page or User token. A User token is changed into a Page token that never "
                  "expires. Stored encrypted; leave blank to keep the current one.",
    )

    class Meta:
        model = PlatformAccount
        fields = ['platform', 'display_name', 'phone_number_id', 'instagram_id', 'verify_token', 'is_active', 'ai_auto_reply', 'ai_require_approval']
        widgets = {'platform': forms.RadioSelect}
        labels = {
            'display_name': "Name in this dashboard",
            'phone_number_id': "Phone Number ID",
            'instagram_id': "Account / Page ID",
            'verify_token': "Custom verify token",
            'is_active': "Active",
            'ai_auto_reply': "AI replies to new messages",
            'ai_require_approval': "Ask a person to approve each AI reply",
        }
        help_texts = {
            'display_name': "Only your team sees this, e.g. \"Sales WhatsApp\".",
            'phone_number_id': "A long number like 1234567890123 — not the phone number itself.",
            'instagram_id': "A long number. Instagram: the Instagram Business Account ID. Facebook: the Page ID.",
            'verify_token': "Leave blank to use the app-wide token shown on the right.",
            'is_active': "Off: messages are not sent or received for this account.",
            'ai_auto_reply': "The website AI assistant answers DMs, collects name, email and mobile, and creates CRM leads.",
            'ai_require_approval': "Replies wait in the Approval Queue until someone approves them.",
        }

    def clean(self):
        data = super().clean()
        platform = data.get('platform')
        if get_provider(platform):  # e.g. Telegram: only a token; the webhook secret is made for you
            if not self.instance.pk and not data.get('raw_access_token'):
                self.add_error('raw_access_token', "Required for a new account (the bot token from @BotFather).")
            if not data.get('verify_token'):
                data['verify_token'] = self.instance.verify_token or secrets.token_urlsafe(24)
            self.token_info, self.token_note = None, ''
            return data
        if platform == PlatformAccount.PLATFORM_WHATSAPP and not data.get('phone_number_id'):
            self.add_error('phone_number_id', "Required for WhatsApp accounts.")
        if platform in (PlatformAccount.PLATFORM_INSTAGRAM, PlatformAccount.PLATFORM_FACEBOOK) and not data.get('instagram_id'):
            label = "Facebook Page ID" if platform == PlatformAccount.PLATFORM_FACEBOOK else "Instagram account ID"
            self.add_error('instagram_id', f"Required for {platform.title()} accounts ({label}).")
        if not self.instance.pk and not data.get('raw_access_token'):
            self.add_error('raw_access_token', "Required for a new account.")
        self.token_info, self.token_note = None, ''
        if data.get('raw_access_token') and not self.errors:
            token, self.token_info, self.token_note, error = TokenService.prepare(
                data['platform'], data.get('instagram_id', ''), data['raw_access_token'])
            if error:
                self.add_error('raw_access_token', error)
            else:
                data['raw_access_token'] = token
        return data

    def save(self, commit=True):
        instance = super().save(commit=False)
        raw_token = self.cleaned_data.get('raw_access_token')
        if raw_token and get_provider(instance.platform):
            instance.set_access_token(raw_token.strip())
            instance.token_is_valid = None  # checked by "Verify connection" right after saving
        elif raw_token:
            instance.set_access_token(raw_token.strip())
            instance.token_is_valid = None  # new token: unknown until Meta confirms
            TokenService.apply(instance, self.token_info, '' if self.token_info else 'Could not reach Meta to check this token.')
        if commit:
            instance.save()
        return instance


class AutoDMRuleForm(forms.ModelForm):
    class Meta:
        model = AutoDMRule
        fields = ['is_enabled', 'message', 'keywords', 'public_reply']
        widgets = {'message': forms.Textarea(attrs={'rows': 3})}
