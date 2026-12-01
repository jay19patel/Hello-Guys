from django.urls import path
from core.views import (
    AuditLogListView,
    BackgroundJobListView,
    CoreOverviewView,
    FollowUpActionView,
    FollowUpChannelCreateView,
    FollowUpChannelListView,
    FollowUpCreateView,
    FollowUpListView,
    HubPortalView,
    NotificationListView,
    NotificationMarkReadView,
    NotificationPageView,
    NotificationUnreadCountView,
    QuickSearchAPIView,
    SchedulerListView,
    SystemHealthView,
    TeamRoleListView,
)

app_name = "core"

urlpatterns = [
    path("", HubPortalView.as_view(), name="portal"),
    path("core/", CoreOverviewView.as_view(), name="overview"),
    path("core/notifications/", NotificationPageView.as_view(), name="notifications-page"),
    path("core/channels/", FollowUpChannelListView.as_view(), name="channels"),
    path("core/jobs/", BackgroundJobListView.as_view(), name="jobs"),
    path("core/schedulers/", SchedulerListView.as_view(), name="schedulers"),
    path("core/health/", SystemHealthView.as_view(), name="health"),
    path("core/users/", TeamRoleListView.as_view(), name="users"),
    path("core/audit/", AuditLogListView.as_view(), name="audit"),
    path("search/", QuickSearchAPIView.as_view(), name="search"),
    path("notifications/", NotificationListView.as_view(), name="notifications"),
    path("notifications/unread-count/", NotificationUnreadCountView.as_view(), name="notifications-unread-count"),
    path("notifications/read/", NotificationMarkReadView.as_view(), name="notifications-read"),
    path("follow-ups/", FollowUpListView.as_view(), name="follow-ups"),
    path("follow-ups/create/", FollowUpCreateView.as_view(), name="follow-up-create"),
    path("follow-ups/channels/create/", FollowUpChannelCreateView.as_view(), name="follow-up-channel-create"),
    path("follow-ups/<int:pk>/action/", FollowUpActionView.as_view(), name="follow-up-action"),
    # Legacy URL aliases
    path("reminders/", FollowUpListView.as_view(), name="reminders"),
    path("reminders/create/", FollowUpCreateView.as_view(), name="reminder-create"),
    path("reminders/channels/create/", FollowUpChannelCreateView.as_view(), name="reminder-channel-create"),
    path("reminders/<int:pk>/action/", FollowUpActionView.as_view(), name="reminder-action"),
]
