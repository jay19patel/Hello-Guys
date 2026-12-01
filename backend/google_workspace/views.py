"""Google Workspace views (/google/): overview, OAuth setup & connect/callback, Drive files, and sync triggers."""

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.crypto import get_random_string
from django.views import View
from django.views.generic import ListView, TemplateView

from core import audit
from core.roles import ADMIN, AGENT, VIEWER, RoleRequiredMixin, get_role, has_role
from core.safety import ActionsMixin, int_or
from google_workspace import services as google
from google_workspace.forms import GoogleCredentialsForm
from google_workspace.models import GoogleAccount, GoogleFile

OAUTH_SALT = "google_workspace.oauth"
PAGE_SIZE = 25


def redirect_uri(request) -> str:
    return request.build_absolute_uri(reverse("google_workspace:callback"))


class GoogleWorkspaceView(RoleRequiredMixin):
    """Base mixin providing role context for google_workspace templates."""

    role = VIEWER
    edit_role = AGENT

    def get_context_data(self, **kwargs):
        user = self.request.user
        account = GoogleAccount.get_solo()
        return super().get_context_data(
            google_role=get_role(user),
            can_edit=has_role(user, AGENT),
            is_admin=has_role(user, ADMIN),
            google_account=account,
            google_connected=account.is_connected,
            **kwargs,
        )

    def require(self, role: str) -> None:
        if not has_role(self.request.user, role):
            raise PermissionDenied(f"This needs the {role} role.")


class GoogleActionsMixin(ActionsMixin):
    action_exceptions = (google.GoogleError,)

    def handle_action_error(self, request, exc: Exception):
        messages.error(request, f"Google: {exc}")
        return redirect(request.path)


class GoogleOverviewView(GoogleWorkspaceView, GoogleActionsMixin, TemplateView):
    """Google Workspace dashboard: connection status, scopes, Calendar/Drive/Gmail sync controls."""

    template_name = "google_workspace/overview.html"

    def get_context_data(self, **kwargs):
        from crm import email_service
        from crm.models import EmailMessage, Meeting

        account = GoogleAccount.get_solo()
        return super().get_context_data(
            account=account,
            scopes=google.SCOPES,
            files_count=GoogleFile.objects.count(),
            synced_meetings_count=Meeting.objects.exclude(google_event_id="").count(),
            gmail_synced_count=EmailMessage.objects.exclude(gmail_message_id="").count(),
            gmail_total_count=EmailMessage.objects.count(),
            gmail_send_enabled=email_service._has_gmail_scope(account, "send"),
            gmail_read_enabled=email_service._has_gmail_scope(account, "readonly"),
            recent_files=GoogleFile.objects.select_related("customer").order_by("-created_at")[:6],
            **kwargs,
        )

    def post_sync_calendar(self):
        result = google.import_calendar_events()
        messages.success(
            self.request,
            f"Google Calendar synced ({result['created']} imported, {result['updated']} updated).",
        )
        return redirect("google_workspace:overview")

    def post_sync_drive(self):
        changed = google.pull_files()
        messages.success(self.request, f"Google Drive synced ({changed} file(s) updated).")
        return redirect("google_workspace:overview")

    def post_sync_gmail(self):
        from crm import email_service

        count = email_service.sync_inbound_emails()
        messages.success(
            self.request,
            f"Synced Gmail: {count} new customer repl{'y' if count == 1 else 'ies'}.",
        )
        return redirect("google_workspace:overview")


class GoogleAuthSettingsView(GoogleWorkspaceView, GoogleActionsMixin, TemplateView):
    """OAuth credentials configuration, Connect / Reconnect / Disconnect Google account."""

    role = edit_role = ADMIN
    template_name = "google_workspace/auth.html"

    def get_context_data(self, **kwargs):
        account = GoogleAccount.get_solo()
        kwargs.setdefault("form", GoogleCredentialsForm(instance=account))
        return super().get_context_data(
            account=account,
            redirect_uri=redirect_uri(self.request),
            scopes=google.SCOPES,
            **kwargs,
        )

    def post_credentials(self):
        form = GoogleCredentialsForm(self.request.POST, instance=GoogleAccount.get_solo())
        if not form.is_valid():
            return self.rerender(form=form)
        form.save()
        audit.log_event(self.request, app="google_workspace", action="credentials_saved", target_label="Google OAuth Credentials", target_url="/google/auth/")
        messages.success(self.request, "Google OAuth credentials saved.")
        return redirect("google_workspace:auth")

    def post_disconnect(self):
        acc = GoogleAccount.get_solo()
        email = acc.email or "Google account"
        google.disconnect(acc)
        audit.log_event(self.request, app="google_workspace", action="oauth_disconnected", target_label=email, target_url="/google/auth/")
        messages.success(self.request, "Google disconnected.")
        return redirect("google_workspace:auth")


class GoogleConnectView(GoogleWorkspaceView, View):
    """Start Google OAuth2 + PKCE flow."""

    role = edit_role = ADMIN
    http_method_names = ["post"]

    def post(self, request):
        nonce = get_random_string(32)
        state = signing.dumps({"nonce": nonce, "user": request.user.pk}, salt=OAUTH_SALT)
        try:
            url, verifier = google.auth_url(GoogleAccount.get_solo(), redirect_uri(request), state)
        except google.GoogleError as exc:
            messages.error(request, str(exc))
            return redirect("google_workspace:auth")
        request.session["google_workspace_oauth"] = {"nonce": nonce, "verifier": verifier}
        return redirect(url)


class GoogleCallbackView(GoogleWorkspaceView, View):
    """Handle Google OAuth2 callback."""

    role = ADMIN

    def get(self, request):
        saved = request.session.pop("google_workspace_oauth", None) or {}
        try:
            state = signing.loads(request.GET.get("state", ""), salt=OAUTH_SALT, max_age=600)
        except signing.BadSignature:
            state = {}
        if not saved.get("nonce") or state.get("nonce") != saved["nonce"] or state.get("user") != request.user.pk:
            raise Http404
        if error := request.GET.get("error"):
            messages.error(request, f"Google sign-in was cancelled ({error}).")
            return redirect("google_workspace:auth")
        try:
            account = google.exchange_code(
                GoogleAccount.get_solo(),
                request.GET.get("code", ""),
                redirect_uri(request),
                saved["verifier"],
            )
        except google.GoogleError as exc:
            messages.error(request, f"Google: {exc}")
            return redirect("google_workspace:auth")
        audit.log_event(request, app="google_workspace", action="oauth_connected", target_label=account.email or "Google account", target_url="/google/auth/")
        messages.success(request, f"Connected Google account {account.email}.")
        return redirect("google_workspace:auth")


class GoogleFileListView(GoogleWorkspaceView, GoogleActionsMixin, ListView):
    """Unified list of all Google Drive files synced across customers."""

    template_name = "google_workspace/files.html"
    context_object_name = "files"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        qs = GoogleFile.objects.select_related("customer", "created_by").order_by("-created_at")
        q = self.request.GET.get("q", "").strip()
        kind = self.request.GET.get("kind", "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(customer__name__icontains=q) | Q(google_id__icontains=q))
        if kind in GoogleFile.Kind.values:
            qs = qs.filter(kind=kind)
        return qs

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            kind_filter=self.request.GET.get("kind", "").strip(),
            kind_choices=GoogleFile.Kind.choices,
            **kwargs,
        )

    def post_sync(self):
        changed = google.pull_files()
        messages.success(self.request, f"Synced Drive files ({changed} updated).")
        return redirect("google_workspace:files")

    def post_delete(self):
        self.require(ADMIN)
        gfile = get_object_or_404(GoogleFile, pk=int_or(self.request.POST.get("file"), 0))
        name = gfile.name
        google.delete_file(gfile)
        messages.success(self.request, f"Moved \"{name}\" to Google Drive trash.")
        return redirect("google_workspace:files")


class GoogleEmailListView(GoogleWorkspaceView, GoogleActionsMixin, ListView):
    """Gmail messages view inside Google Workspace (/google/emails/)."""

    template_name = "google_workspace/emails.html"
    context_object_name = "emails"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        from crm.models import EmailMessage

        qs = EmailMessage.objects.select_related("customer", "opportunity", "sent_by").order_by("-sent_at")
        q = self.request.GET.get("q", "").strip()
        direction = self.request.GET.get("direction", "").strip()
        scope = self.request.GET.get("scope", "").strip()
        if q:
            qs = qs.filter(
                Q(subject__icontains=q)
                | Q(body__icontains=q)
                | Q(sender__icontains=q)
                | Q(recipient__icontains=q)
                | Q(customer__name__icontains=q)
            )
        if direction:
            qs = qs.filter(direction=direction)
        if scope == "gmail":
            qs = qs.exclude(gmail_message_id="")
        return qs

    def get_context_data(self, **kwargs):
        from crm import email_service
        from crm.models import EmailMessage

        account = GoogleAccount.get_solo()
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            direction=self.request.GET.get("direction", "").strip(),
            scope=self.request.GET.get("scope", "").strip(),
            directions=EmailMessage.Direction.choices,
            gmail_send_enabled=email_service._has_gmail_scope(account, "send"),
            gmail_read_enabled=email_service._has_gmail_scope(account, "readonly"),
            **kwargs,
        )

    def post_sync_gmail(self):
        from crm import email_service

        count = email_service.sync_inbound_emails()
        messages.success(
            self.request,
            f"Synced Gmail: {count} new repl{'y' if count == 1 else 'ies'}.",
        )
        return redirect("google_workspace:emails")


class GoogleCalendarListView(GoogleWorkspaceView, GoogleActionsMixin, ListView):
    """Google Calendar & Meet sync view inside Google Workspace (/google/calendar/)."""

    template_name = "google_workspace/calendar.html"
    context_object_name = "meetings"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        from crm.models import Meeting

        qs = Meeting.objects.select_related("customer", "organizer").order_by("-start_at")
        q = self.request.GET.get("q", "").strip()
        sync_state = self.request.GET.get("sync", "").strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(customer__name__icontains=q) | Q(attendees__icontains=q))
        if sync_state == "synced":
            qs = qs.exclude(google_event_id="")
        elif sync_state == "error":
            qs = qs.exclude(sync_error="")
        elif sync_state == "local":
            qs = qs.filter(google_event_id="")
        return qs

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            q=self.request.GET.get("q", "").strip(),
            sync_filter=self.request.GET.get("sync", "").strip(),
            **kwargs,
        )

    def post_sync_calendar(self):
        result = google.import_calendar_events()
        messages.success(
            self.request,
            f"Google Calendar synced ({result['created']} imported, {result['updated']} updated).",
        )
        return redirect("google_workspace:calendar")

