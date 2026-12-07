from django.urls import path

from creative_studio import views

app_name = "creative_studio"

urlpatterns = [
    path("", views.AssetListView.as_view(), name="assets"),
    path("ideas/", views.IdeasView.as_view(), name="ideas"),
    path("production/", views.ProductionView.as_view(), name="production"),
    path("<int:pk>/", views.AssetDetailView.as_view(), name="asset"),
    path("<int:pk>/file/", views.AssetFileView.as_view(), name="file"),
    path("<int:pk>/image/<str:slot>/", views.AssetImageView.as_view(), name="image"),
    path("<int:pk>/slide/<int:n>/", views.SlideView.as_view(), name="slide"),
    path("<int:pk>/thumb/", views.ThumbView.as_view(), name="thumb"),
    path("<int:pk>/carousel.pdf", views.CarouselPdfView.as_view(), name="carousel-pdf"),
    path("music/", views.MusicView.as_view(), name="music"),
    path("music/<str:pk>/file/", views.MusicFileView.as_view(), name="music-file"),
    path("voices/", views.VoicesView.as_view(), name="voices"),
    path("voices/<int:pk>/file/", views.VoiceFileView.as_view(), name="voice-file"),
    path("skills/", views.SkillsView.as_view(), name="skills"),
]
