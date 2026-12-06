from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView
from django.contrib.auth import views as auth_views
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.throttling import ScopedRateThrottle
from meta_connector.views import (
    AccountDetailView, AccountFormView, ApprovalActionView, ApprovalQueueView, AutoDMRedirectView, ChatListView,
    ContactDetailView, DashboardIndexView, MessageLogView, MetaAppView, SettingsView, WebhookActionsView,
    WebhookLogView,
)


class ThrottledObtainAuthToken(ObtainAuthToken):
    """Username/password -> API token, rate limited per IP (password guessing)."""
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'


urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/token/', ThrottledObtainAuthToken.as_view(), name='api_token_auth'),

    # Meta Inbox (/meta/)
    path('meta/login/', auth_views.LoginView.as_view(template_name='dashboard/login.html', redirect_authenticated_user=True), name='dashboard-login'),
    path('meta/logout/', auth_views.LogoutView.as_view(), name='dashboard-logout'),
    path('meta/settings/', SettingsView.as_view(), name='dashboard-settings'),
    path('meta/settings/app/', MetaAppView.as_view(), name='dashboard-meta-app'),
    path('meta/settings/accounts/new/', AccountFormView.as_view(), name='dashboard-account-new'),
    path('meta/settings/accounts/<int:pk>/edit/', AccountFormView.as_view(), name='dashboard-account-edit'),
    path('meta/webhooks/', WebhookActionsView.as_view(), name='dashboard-webhooks'),
    path('meta/webhooks/logs/', WebhookLogView.as_view(), name='dashboard-webhook-logs'),
    path('meta/chats/', ChatListView.as_view(), name='dashboard-chats'),
    path('meta/messages/', MessageLogView.as_view(), name='dashboard-messages'),
    path('meta/auto-dm/', AutoDMRedirectView.as_view(), name='dashboard-autodm-rules'),  # moved into the Instagram account page
    path('meta/auto-dm/logs/', AutoDMRedirectView.as_view(), {'logs': True}, name='dashboard-autodm-logs'),
    path('meta/accounts/<int:pk>/', AccountDetailView.as_view(), name='dashboard-account'),
    path('meta/insights/', RedirectView.as_view(pattern_name='dashboard', query_string=True), name='dashboard-insights'),
    path('meta/contacts/<int:pk>/', ContactDetailView.as_view(), name='dashboard-contact'),
    path('meta/approvals/', ApprovalQueueView.as_view(), name='dashboard-approvals'),
    path('meta/approvals/<int:pk>/action/', ApprovalActionView.as_view(), name='dashboard-approval-action'),
    path('meta/', DashboardIndexView.as_view(), name='dashboard'),
    path('dashboard/', RedirectView.as_view(pattern_name='dashboard', permanent=False)),

    # CMS Studio (/cms/)
    path('cms/', include('cms.studio_urls', namespace='cms_studio')),

    # APIs (read-only for frontend, write for inquiries)
    path('api/meta/', include('meta_connector.urls', namespace='meta_connector')),
    path('', include('conversations.urls')),  # AI → Website Chat, /chats/<id>/ (open any chat)
    path('api/cms/', include('cms.urls', namespace='cms')),
    path('crm/', include('crm.urls', namespace='crm')),
    path('pms/', include('pms.urls', namespace='pms')),
    path('creative-studio/', include('creative_studio.urls', namespace='creative_studio')),
    path('google/', include('google_workspace.urls', namespace='google_workspace')),

    # Hello Guy AI — chat UI + REST API + SSE stream
    path('', include('hello_guy_ai.urls')),
    # Core portal + global notifications
    path('', include('core.urls', namespace='core')),
]
