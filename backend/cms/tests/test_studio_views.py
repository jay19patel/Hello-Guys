"""Tests for the new CMS Studio UI (/cms/)."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from cms.models import (
    AboutBlock,
    AboutProfile,
    AboutStat,
    BlogComment,
    BlogPost,
    FAQ,
    Project,
    ProjectSection,
    SiteSettings,
    Solution,
    TechSkill,
    Testimonial,
    WorkflowStep,
    YouTubeVideo,
)
from meta_connector.roles import ADMIN, AGENT, VIEWER


class CMSStudioViewsTest(TestCase):
    def setUp(self):
        self.admin_user = get_user_model().objects.create_user(
            username="admin_user", password="password123", is_superuser=True, is_staff=True
        )
        self.agent_user = get_user_model().objects.create_user(
            username="agent_user", password="password123"
        )
        agent_group, _ = Group.objects.get_or_create(name=AGENT)
        self.agent_user.groups.add(agent_group)

        self.viewer_user = get_user_model().objects.create_user(
            username="viewer_user", password="password123"
        )
        viewer_group, _ = Group.objects.get_or_create(name=VIEWER)
        self.viewer_user.groups.add(viewer_group)

    def test_overview_accessible_to_viewer(self):
        self.client.force_login(self.viewer_user)
        response = self.client.get(reverse("cms_studio:overview"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CMS Studio Overview")

    def test_blog_post_list_and_create(self):
        self.client.force_login(self.agent_user)
        # Create
        response = self.client.post(
            reverse("cms_studio:blog-create"),
            {
                "title": "Scaling Django on K8s",
                "slug": "scaling-django-on-k8s",
                "category": "Architecture",
                "content": "# Test content",
                "link_text": "Read",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(BlogPost.objects.filter(slug="scaling-django-on-k8s").count(), 1)

        # List
        list_res = self.client.get(reverse("cms_studio:blog-list"))
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, "Scaling Django on K8s")

    def test_blog_comment_moderation(self):
        post = BlogPost.objects.create(title="Sample Post", content="Sample")
        comment = BlogComment.objects.create(post=post, author_name="Visitor", text="Great post!", is_approved=False)

        self.client.force_login(self.agent_user)
        response = self.client.post(
            reverse("cms_studio:comments"),
            {"id": comment.pk, "action": "toggle"},
        )
        self.assertEqual(response.status_code, 302)
        comment.refresh_from_db()
        self.assertTrue(comment.is_approved)

    def test_project_and_section_actions(self):
        self.client.force_login(self.agent_user)
        # Create Project
        res = self.client.post(
            reverse("cms_studio:project-create"),
            {
                "title": "NJTechStudio Web",
                "slug": "njtechstudio-web",
                "description": "Full platform build",
                "category": "Web Application",
                "status": "Live",
                "order": 1,
                "is_active": True,
            },
        )
        self.assertEqual(res.status_code, 302)
        project = Project.objects.get(slug="njtechstudio-web")

        # Add Section
        sec_res = self.client.post(
            reverse("cms_studio:project-sections", args=[project.pk]),
            {
                "action": "add-section",
                "title": "Architecture Overview",
                "section_type": "text",
                "content": "Built with Django and Tailwind.",
                "order": 0,
            },
        )
        self.assertEqual(sec_res.status_code, 302)
        self.assertEqual(project.sections.count(), 1)

    def test_generic_section_list_and_toggle(self):
        faq = FAQ.objects.create(question="Is it scalable?", answer="Yes.", category="Tech", order=1, is_active=True)
        self.client.force_login(self.agent_user)
        # View list
        res = self.client.get(reverse("cms_studio:section-list", args=["faqs"]))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Is it scalable?")

        # Toggle active
        toggle_res = self.client.post(
            reverse("cms_studio:section-list", args=["faqs"]),
            {"id": faq.pk, "action": "toggle-active"},
        )
        self.assertEqual(toggle_res.status_code, 302)
        faq.refresh_from_db()
        self.assertFalse(faq.is_active)

    def test_site_settings_and_about_admin_only(self):
        # Viewer denied
        self.client.force_login(self.viewer_user)
        res = self.client.get(reverse("cms_studio:settings"))
        self.assertEqual(res.status_code, 403)

        # Admin allowed
        self.client.force_login(self.admin_user)
        res = self.client.get(reverse("cms_studio:settings"))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Website Settings")
