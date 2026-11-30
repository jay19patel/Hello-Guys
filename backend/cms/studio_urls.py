"""URL patterns for the custom CMS Studio UI (/cms/)."""

from django.urls import path

from cms import studio_views as views

app_name = "cms_studio"

urlpatterns = [
    path("", views.CMSOverviewView.as_view(), name="overview"),
    path("settings/", views.CMSSettingsView.as_view(), name="settings"),
    path("about/", views.CMSAboutProfileView.as_view(), name="about"),
    path("blog/", views.BlogPostListView.as_view(), name="blog-list"),
    path("blog/new/", views.BlogPostCreateView.as_view(), name="blog-create"),
    path("blog/<int:pk>/", views.BlogPostUpdateView.as_view(), name="blog-edit"),
    path("comments/", views.BlogCommentListView.as_view(), name="comments"),
    path("projects/", views.ProjectListView.as_view(), name="project-list"),
    path("projects/new/", views.ProjectCreateView.as_view(), name="project-create"),
    path("projects/<int:pk>/", views.ProjectUpdateView.as_view(), name="project-edit"),
    path("projects/<int:pk>/sections/", views.ProjectSectionActionView.as_view(), name="project-sections"),
    path("<str:section>/", views.CMSModelListView.as_view(), name="section-list"),
    path("<str:section>/new/", views.CMSModelCreateView.as_view(), name="section-create"),
    path("<str:section>/<int:pk>/", views.CMSModelUpdateView.as_view(), name="section-edit"),
]
