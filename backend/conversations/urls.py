from django.urls import path

from conversations import views

app_name = "conversations"

urlpatterns = [
    path("inbox/", views.InboxView.as_view(), name="inbox"),
    path("ai/website-chat/", views.WebsiteChatListView.as_view(), name="website-chat"),
    path("ai/website-chat/<uuid:thread_id>/", views.WebsiteChatView.as_view(), name="website-chat-thread"),
    path("chats/<uuid:thread_id>/", views.open_chat, name="open"),  # any channel: redirects to its chat page
]
