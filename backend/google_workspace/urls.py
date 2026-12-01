from django.urls import path

from google_workspace import views

app_name = "google_workspace"

urlpatterns = [
    path("", views.GoogleOverviewView.as_view(), name="overview"),
    path("auth/", views.GoogleAuthSettingsView.as_view(), name="auth"),
    path("connect/", views.GoogleConnectView.as_view(), name="connect"),
    path("callback/", views.GoogleCallbackView.as_view(), name="callback"),
    path("files/", views.GoogleFileListView.as_view(), name="files"),
    path("emails/", views.GoogleEmailListView.as_view(), name="emails"),
    path("calendar/", views.GoogleCalendarListView.as_view(), name="calendar"),
]
