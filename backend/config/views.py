"""Project-level pages that span several apps."""

import platform
from datetime import datetime, time, timedelta

import django
from django.db.models import Count, Q
from django.utils import timezone
from django.views.generic import TemplateView

from cms.models import BlogPost, Project as CMSProject, Solution
from core.models import FollowUp, GlobalNotification
from crm.models import Customer, Meeting, Opportunity
from google_workspace.models import GoogleAccount, GoogleFile
from hello_guy_ai.models import Run, Thread
from meta_connector.models import Contact, PendingAIReply, PlatformAccount
from core.roles import RoleRequiredMixin, get_role
from pms.models import Project as PMSProject, Task as PMSTask
from creative_studio.models import CreativeAsset


def _greeting_for_hour(hour: int) -> str:
    if hour < 12:
        return 'Good morning'
    if hour < 17:
        return 'Good afternoon'
    return 'Good evening'


class HubPortalView(RoleRequiredMixin, TemplateView):
    """/ : Minimalistic app launcher showing every workspace module and today's attention strip."""

    template_name = 'portal.html'

    def get_context_data(self, **kwargs):
        now = timezone.now()
        tz = timezone.get_current_timezone()
        today_date = timezone.localdate(now)
        today_start = datetime.combine(today_date, time.min, tzinfo=tz)
        today_end = today_start + timedelta(days=1)

        accounts = PlatformAccount.objects.filter(is_active=True).aggregate(
            accounts_count=Count('id'),
            wa_count=Count('id', filter=Q(platform=PlatformAccount.PLATFORM_WHATSAPP)),
            ig_count=Count('id', filter=Q(platform=PlatformAccount.PLATFORM_INSTAGRAM)),
        )
        opportunities = Opportunity.objects.aggregate(
            open_count=Count('id', filter=Q(status__in=Opportunity.OPEN)),
            new_count=Count('id', filter=Q(status=Opportunity.Status.NEW)),
        )
        fu_agg = FollowUp.objects.filter(status=FollowUp.Status.PENDING).aggregate(
            pending=Count('id'),
            overdue=Count('id', filter=Q(due_at__lt=now)),
            today=Count('id', filter=Q(due_at__gte=today_start, due_at__lt=today_end)),
        )
        waiting = Thread.objects.filter(needs_human=True).exclude(external_id="")
        waiting_web = waiting.filter(external_id__startswith="web:").count()  # AI → Website Chat
        waiting_meta = waiting.exclude(external_id__startswith="web:").count()  # Meta → Chats
        meetings_today = Meeting.objects.filter(
            status=Meeting.Status.SCHEDULED,
            start_at__gte=now - timedelta(hours=1),
            start_at__lt=today_end,
        ).count()
        pending_approvals = PendingAIReply.objects.filter(status=PendingAIReply.STATUS_PENDING).count()
        unread_notifications = GlobalNotification.objects.filter(user=self.request.user, is_read=False).count()
        google_account = GoogleAccount.get_solo()
        local_now = timezone.localtime(now)
        user = self.request.user

        return super().get_context_data(
            greeting=_greeting_for_hour(local_now.hour),
            user_display_name=user.get_full_name() or user.username,
            user_role=get_role(user) or ('Superuser' if user.is_superuser else 'Member'),
            core_module={
                'pending_followups': fu_agg['pending'] or 0,
                'overdue_followups': fu_agg['overdue'] or 0,
                'unread_notifications': unread_notifications,
                'url': '/core/',
            },
            crm_module={
                **opportunities,
                'customers_count': Customer.objects.count(),
                'url': '/crm/',
            },
            cms_module={
                'solutions_count': Solution.objects.count(),
                'projects_count': CMSProject.objects.count(),
                'blogs_count': BlogPost.objects.count(),
                'url': '/cms/',
            },
            pms_module={
                'projects_count': PMSProject.objects.count(),
                'open_tasks': PMSTask.objects.exclude(status=PMSTask.Status.DONE).count(),
                'url': '/pms/',
            },
            meta_module={
                **accounts,
                'contacts_count': Contact.objects.count(),
                'pending_approvals': pending_approvals,
                'url': '/channels/',
            },
            studio_module={
                'assets_count': CreativeAsset.objects.count(),
                'busy_count': CreativeAsset.objects.filter(
                    status__in=[CreativeAsset.Status.SCRIPTING, CreativeAsset.Status.RENDERING]).count(),
                'url': '/creative-studio/',
            },
            ai_module={
                'threads_count': Thread.objects.count(),
                'active_runs': Run.objects.filter(status__in=[Run.Status.RUNNING, Run.Status.PAUSED]).count(),
                'url': '/ai/analytics/',
            },
            google_module={
                'is_connected': google_account.is_connected,
                'email': google_account.email,
                'files_count': GoogleFile.objects.count(),
                'synced_meetings': Meeting.objects.exclude(google_event_id='').count(),
                'url': '/google/',
            },
            attention={
                'overdue_followups': fu_agg['overdue'] or 0,
                'today_followups': fu_agg['today'] or 0,
                'waiting_web_chats': waiting_web,
                'waiting_meta_chats': waiting_meta,
                'pending_approvals': pending_approvals,
                'meetings_today': meetings_today,
            },
            python_version=platform.python_version(),
            django_version=django.__version__,
            **kwargs,
        )
